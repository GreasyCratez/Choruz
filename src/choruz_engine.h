// choruz_engine.h - Choruz DSP: a chorus / ensemble / flanger driven by a dynamics tracker and a pitch tracker through a
// patch bay, modelled on the Gamechanger Audio AUTO Chorus. Original code; numbers from the maker's quick guide, the
// rest is our reading (docs/DESIGN.md).
//
// SPDX-License-Identifier: MIT
//
// Header-only and free of the plugin framework, so tests/dsp_test.cpp drives it directly. Knob values are the pedal's MIDI
// values (0..127 floats); switches are indices.
//
// Signal flow, per channel (the pedal is stereo-capable; the right channel's LFO is shifted by WIDTH):
//
//   in -> x LEVEL (IN / WET modes) + feedback -> delay line (4096 samples, cubic read)
//      -> 1 voice (CHORUS ~7-25 ms, FLANGE ~0.3-6 ms) or 3 voices at 120 degrees (ENSEMBLE ~10-30 ms)
//      -> wet; feedback = wet -> 6 kHz low-pass -> DC block -> knee clip (linear to 0.4, saturates at 0.5) x FEEDBACK
//      -> IN: dry + wet | WET: wet | MIX: dry x (1 - LEVEL) + wet x LEVEL -> ON / bypass -> x Level (ours)
//
// The AUTO part. Two trackers read the input (mono sum):
//   DYNAMICS: a level meter on a bar (the calibrated peak is the top), a THRESHOLD (the DYNAMICS knob), a CV 0..1 made in
//             FAST (onsets, RELEASE sets the fall), RISE (climbs while above) or GATE (jumps to max) mode.
//   PITCH:    NOTE (zones round the CENTER PITCH), TONE (brightness against the calibrated brightness) or V/OCT (bipolar
//             volts, 0.2 / 1 / 6 per octave); RAMP glides the output. The pitch finder is a YIN-style search on a 8 kHz
//             copy of the signal, one 10 ms hop at a time, chunked across blocks so no block does a whole search.
// The patch bay routes none / DYN / PITCH into each of LEVEL, RATE, DEPTH and FEEDBACK. AUTOMATION MODE SUM adds
// cv x attenuverter to the knob; ALT moves the parameter between the mini knob's value (no CV) and the main knob (CV 1);
// EXT lets the trackers gate / duck an internal LFO (the pedal has an external jack, we do not) that is added to the knob.
// AUTO off: every CV ignored, the knobs rule.
//
// BENT page: bends of this circuit (WANDER, BIT ROT, STARVE, LEAK, HUM, SHORT, WORD). Each draws from its own random
// generator and is skipped while BEND is down, so the stock output never changes (tests check it bit for bit).

#pragma once

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>

namespace ch {

constexpr float kPi = 3.14159265358979f;
constexpr int kCtl = 16;                 // control block (samples)
constexpr int kBuf = 4096;               // delay line, power of two (42 ms at 96 kHz would need 4096)
constexpr int kMask = kBuf - 1;

enum Algo { kChorus = 0, kEnsemble = 1, kFlange = 2 };
enum Shape { kSaw = 0, kSine = 1, kRamp = 2 };
enum LevelMode { kIn = 0, kWet = 1, kMix = 2 };
enum DynMode { kFast = 0, kRise = 1, kGate = 2 };
enum PitchMode { kNote = 0, kTone = 1, kVoct = 2 };
enum AutoMode { kSum = 0, kExt = 1, kAlt = 2 };

// ----------------------------------------------------------------------------------------------------------------
// Value maps
// ----------------------------------------------------------------------------------------------------------------
inline float clamp127(float v) { return std::min(127.0f, std::max(0.0f, v)); }
inline float n127(float v) { return clamp127(v) / 127.0f; }
inline float clamp01(float v) { return std::min(1.0f, std::max(0.0f, v)); }
// switch index from a CC thirds value (0-42 / 43-84 / 85-127)
inline int third(float v) { return v < 42.5f ? 0 : (v < 84.5f ? 1 : 2); }

// Level (ours): 64 = unity, 0 = off, 127 = +11.8 dB
inline float levelGain(float v) { return v < 0.5f ? 0.0f : std::pow(10.0f, ((v - 64.0f) * 0.1875f) / 20.0f); }
// attenuverter: 0..63 = -1..0, 64..127 = 0..1, with a small dead zone round the centre detent
inline float attOf(float v)
{
    const float a = (clamp127(v) - 63.5f) / 63.5f;
    return std::fabs(a) < 0.03f ? 0.0f : a;
}
// RATE: 0 Hz (frozen: DEPTH then sets a static delay), then 0.05 .. 2 Hz over the bottom half, 2 .. 819.16 Hz over the top
inline float rateHz(float v)
{
    if (v < 0.5f) return 0.0f;
    const float x = std::min(1.0f, std::max(0.0f, (v - 1.0f) / 126.0f));
    return x < 0.5f ? 0.05f * std::pow(40.0f, x / 0.5f) : 2.0f * std::pow(409.58f, (x - 0.5f) / 0.5f);
}
inline float rateKnobOf(float hz)   // the inverse, for TRACK TEMPO
{
    if (hz < 0.05f) return 1.0f;
    if (hz >= 819.16f) return 127.0f;
    const float x = hz < 2.0f ? 0.5f * std::log(hz / 0.05f) / std::log(40.0f) : 0.5f + 0.5f * std::log(hz / 2.0f) / std::log(409.58f);
    return 1.0f + x * 126.0f;
}
// FEEDBACK: 0 .. 1.06 (the top sustains: the loop's own filters take the 6 %, the knee clip keeps it bounded)
inline float fbGain(float n)
{
    n = clamp01(n);
    return n < 0.95f ? std::pow(n, 1.5f) : 0.9259f + (n - 0.95f) / 0.05f * 0.1341f;   // 1.06 at the top: the loop's filters take the rest, the knee bounds it
}
// the delay window of each algorithm (ms): centre and half swing, so DEPTH 1 spans centre +- swing
struct Voicing { float centre, swing; int voices; };
inline Voicing voicing(int algo)
{
    switch (algo)
    {
        case kEnsemble: return { 20.0f, 10.0f, 3 };
        case kFlange: return { 3.15f, 2.85f, 1 };
        default: return { 16.0f, 9.0f, 1 };
    }
}
// RELEASE (DYN TIME) : centre 64 = the CV follows the input exactly; lower = it falls faster; higher = it holds longer
inline float releaseHoldSec(float v)   // v > 64: how long the CV holds before falling (0.05 s .. infinite at the top)
{
    if (v >= 126.0f) return 1e9f;
    return 0.05f * std::pow(600.0f, (v - 64.0f) / 62.0f);
}
inline float releaseFastSec(float v)   // v < 64: time constant of the fall while the input is still up (1.5 s .. 0.03 s)
{
    const float u = (64.0f - v) / 64.0f;
    return 1.5f * std::pow(0.02f, std::sqrt(std::max(0.0f, u)));
}
// RAMP (PITCH SLEW): glide time of the pitch CV, 0 .. 1.5 s
inline float rampSec(float v) { const float x = n127(v); return x < 0.01f ? 0.0f : 1.5f * x * x; }
// V/OCT scaling from the PITCH knob: 0.2 V per octave at the bottom, 1 at the middle, 6 at the top
inline float voltsPerOct(float v)
{
    v = clamp127(v);
    return v <= 64.0f ? 0.2f * std::pow(5.0f, v / 64.0f) : std::pow(6.0f, (v - 64.0f) / 63.0f);
}
inline float extLfoHz(float v) { return 0.05f * std::pow(160.0f, n127(v)); }          // 0.05 .. 8 Hz
inline float calDb(float v) { return -40.0f + 40.0f * n127(v); }                      // the calibrated peak: the top of the DYN bar
inline float syncMul(int div) { static const float m[5] = { 0.25f, 0.5f, 1.0f, 2.0f, 4.0f }; return m[std::min(4, std::max(0, div))]; }  // cycles per beat

struct Rng
{
    uint32_t s = 0x9E3779B9u;
    explicit Rng(uint32_t seed = 0x9E3779B9u) : s(seed ? seed : 1u) {}
    float next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return (float)(s >> 8) * (1.0f / 8388608.0f) - 1.0f; }   // -1..1
    float uni() { return 0.5f * next() + 0.5f; }
};

inline float tanhf_(float x)
{
    x = std::min(3.0f, std::max(-3.0f, x));
    return x * (27.0f + x * x) / (27.0f + 9.0f * x * x);
}
// the feedback loop's knee: linear to 0.3, then saturating towards 0.5 (so a loop of gain 1.06 sustains at a calm level and cannot grow)
inline float knee(float x)
{
    const float a = std::fabs(x);
    if (a <= 0.3f) return x;
    const float y = 0.3f + 0.2f * tanhf_((a - 0.3f) * 5.0f);
    return x < 0.0f ? -y : y;
}
inline float dn(float x) { return std::fabs(x) < 1e-20f ? 0.0f : x; }

inline float hermite(const float* b, int idx, float f)
{
    const float xm1 = b[(idx - 1) & kMask], x0 = b[idx & kMask], x1 = b[(idx + 1) & kMask], x2 = b[(idx + 2) & kMask];
    const float c = (x1 - xm1) * 0.5f, v = x0 - x1, w = c + v;
    const float a = w + v + (x2 - x0) * 0.5f, bb = w + a;
    return ((a * f - bb) * f + c) * f + x0;
}

// ----------------------------------------------------------------------------------------------------------------
// The pitch finder: decimate to ~8 kHz, YIN-style difference function over lags for ~60 Hz .. 1.1 kHz, one hop (10 ms)
// at a time, a few lags per call so no block does the whole search.
// ----------------------------------------------------------------------------------------------------------------
struct PitchFinder
{
    static constexpr int N = 512, W = 128, LMIN = 7, LMAX = 134, HOP_MS = 10;
    float ring[N] = {};
    float snap[W + LMAX + 4] = {};
    float d[LMAX + 2] = {};
    int wp = 0, D = 6, dcount = 0, sinceHop = 0, hopLen = 80, lag = 0;
    bool busy = false;
    float fsd = 8000.0f, a = 0.5f, lp1 = 0.0f, lp2 = 0.0f, budget = 0.0f, lagsPerSample = 0.27f, energy = 0.0f;
    float note = 60.0f, conf = 0.0f, f0 = 0.0f, n1 = 60.0f, n2 = 60.0f;
    bool valid = false;
    int hops = 0;

    void prepare(float fs)
    {
        D = std::max(1, (int)std::lround(fs / 8000.0f));
        fsd = fs / (float)D;
        a = 1.0f - std::exp(-2.0f * kPi * 0.38f * fsd / fs * 0.5f * 2.0f);
        hopLen = std::max(8, (int)(fsd * HOP_MS * 0.001f));
        lagsPerSample = (float)(LMAX - LMIN + 2) / (float)(hopLen * D);
        reset();
    }
    void reset()
    {
        std::memset(ring, 0, sizeof ring); wp = 0; dcount = 0; sinceHop = 0; lp1 = lp2 = 0.0f; busy = false; budget = 0.0f;
        valid = false; note = n1 = n2 = 60.0f; conf = 0.0f; hops = 0;
    }
    void push(float x)
    {
        lp1 += a * (x - lp1);
        lp2 += a * (lp1 - lp2);
        if (++dcount >= D)
        {
            dcount = 0;
            ring[wp] = lp2; wp = (wp + 1) & (N - 1);
            ++sinceHop;
        }
    }
    // called once per control block with the frames it covered
    void work(int frames)
    {
        if (!busy && sinceHop >= hopLen)
        {
            sinceHop = 0;
            const int total = W + LMAX;
            double e = 0.0;
            for (int i = 0; i < total; ++i)
            {
                const float s = ring[(wp - total + i) & (N - 1)];
                snap[i] = s;
                if (i >= LMAX) e += (double)s * s;
            }
            energy = (float)std::sqrt(e / W);
            if (energy < 0.004f) { valid = false; }
            else { busy = true; lag = LMIN; }
        }
        if (!busy) return;
        budget += lagsPerSample * (float)frames;
        int todo = (int)budget;
        budget -= (float)todo;
        while (todo-- > 0 && lag <= LMAX)
        {
            double s = 0.0;
            const float* x = snap + LMAX;
            const float* y = snap + LMAX - lag;
            for (int j = 0; j < W; ++j) { const float t = x[j] - y[j]; s += (double)t * t; }
            d[lag++] = (float)s;
        }
        if (lag > LMAX) { finish(); busy = false; }
    }
    void finish()
    {
        float cm[LMAX + 2]; double run = 0.0;
        for (int t = LMIN; t <= LMAX; ++t) { run += d[t]; cm[t] = run > 1e-12 ? d[t] * (float)(t - LMIN + 1) / (float)run : 1.0f; }
        int best = -1;
        for (int t = LMIN + 1; t < LMAX; ++t)
            if (cm[t] < 0.18f) { best = t; while (best + 1 < LMAX && cm[best + 1] < cm[best]) ++best; break; }
        if (best < 0)
        {
            float m = 1e9f; int bi = -1;
            for (int t = LMIN + 1; t < LMAX; ++t) if (cm[t] < m) { m = cm[t]; bi = t; }
            if (bi < 0 || m > 0.45f) { valid = false; return; }
            best = bi;
        }
        float tau = (float)best;
        if (best > LMIN && best < LMAX)
        {
            // the difference function of a sine is A (1 - cos(w x)): solve the three points for x exactly (a parabola
            // reads up to 25 cents sharp near 1 kHz at this sample rate)
            const float y0 = d[best - 1], y1 = d[best], y2 = d[best + 1];
            const float w = 2.0f * kPi / (float)best;
            const float num = (y2 - y0) / std::sin(w), den = (y2 + y0 - 2.0f * y1) / (1.0f - std::cos(w));
            if (den > 1e-12f) { const float x = std::atan2(num, den) / w; if (std::fabs(x) <= 1.0f) tau = (float)best - x; }
        }
        conf = 1.0f - cm[best];
        f0 = fsd / tau;
        const float n = 69.0f + 12.0f * std::log2(f0 / 440.0f);
        // median of three: one wild hop does not move the note
        n2 = n1; n1 = note; note = n;
        const float lo = std::min(n, std::min(n1, n2)), hi = std::max(n, std::max(n1, n2));
        if (hops >= 2) note = n + n1 + n2 - lo - hi;
        ++hops;
        valid = true;
    }
};

// ----------------------------------------------------------------------------------------------------------------
struct Settings
{
    float level = 64, fxLevel = 64, levelAuto = 64, depth = 64, depthAuto = 64, dynamics = 64, release = 64, rate = 64, rateAuto = 64;
    float feedback = 0, fbAuto = 64, pitch = 64, ramp = 0, centerNote = 52, extRate = 40, width = 32, inputCal = 96, toneCal = 40;
    int levelMode = kMix, dynMode = kFast, inputLevel = 0, pitchMode = kNote, shape = kSine, algo = kChorus, autoMode = kSum;
    int patch[4] = { 0, 0, 0, 0 };          // LEVEL, RATE, DEPTH, FEEDBACK: 0 none, 1 DYN, 2 PITCH
    bool autoOn = true, on = true, cal = false, center = false, track = false, sync = false;
    int syncDiv = 2;
    double bpm = 120.0;                      // filled by the shell while the MPC plays and Sync MPC is on
    bool syncActive = false;
    // BENT
    bool bend = false;
    float bWander = 0, bRot = 0, bStarve = 0, bLeak = 0, bHum = 0, bShort = 0;
    int bWord = 0;
};

// what the screen thread reads (written once per block by the audio thread)
struct Pub
{
    std::atomic<float> dynPos{ 0.0f }, dynCv{ 0.0f }, pitCursor{ -1.0f }, pitCv{ 0.0f }, cvIn[4], rateHz{ 0.0f };
    std::atomic<int> calSeq{ 0 }, centerSeq{ 0 }, trackSeq{ 0 };
    std::atomic<float> calDbVal{ -9.0f }, calTone{ 0.3f }, capNote{ 52.0f }, trackHzVal{ 1.0f };
    std::atomic<float> bright{ 0.0f }, peakLvl{ 0.0f };
    Pub() { for (auto& c : cvIn) c.store(0.0f); }
};

class Engine
{
public:
    Pub pub;
    // CV values of the last control block (read by tests)
    float dynCv = 0.0f, pitchCv = 0.0f, dynPos = 0.0f, bright = 0.0f, pitchNote = 0.0f;
    bool pitchValid = false;
    float curRateHz = 0.0f, curDelayMs = 0.0f, voiceMs[3] = {};

    Engine() { for (int i = 0; i < 1025; ++i) sinTab_[i] = std::sin(2.0f * kPi * (float)i / 1024.0f); reset(); }

    void prepare(float fs)
    {
        fs_ = fs > 1000.0f ? fs : 48000.0f;
        pf_.prepare(fs_);
        lpFb_ = 1.0f - std::exp(-2.0f * kPi * 6000.0f / fs_);
        dcA_ = 1.0f - std::exp(-2.0f * kPi * 20.0f / fs_);
        lfoLp_ = 1.0f - std::exp(-2.0f * kPi * 2500.0f / fs_);
        smA_ = 1.0f - std::exp(-1.0f / (0.004f * fs_));
        envAttack_ = 1.0f - std::exp(-1.0f / (0.0006f * fs_));
        envRelease_ = 1.0f - std::exp(-1.0f / (0.060f * fs_));
        slowA_ = 1.0f - std::exp(-1.0f / (0.25f * fs_));
        fastA_ = 1.0f - std::exp(-1.0f / (0.004f * fs_));
        brA_ = 1.0f - std::exp(-1.0f / (0.030f * fs_));
        hpA_ = 1.0f - std::exp(-2.0f * kPi * 1800.0f / fs_);
        reset();
    }
    void reset()
    {
        std::memset(bufL_, 0, sizeof bufL_); std::memset(bufR_, 0, sizeof bufR_);
        wp_ = 0; phase_ = 0.0; extPhase_ = 0.0;
        lfoInit_ = false;
        for (auto& v : lfoS_) for (auto& x : v) x = 0.0f;
        fbL_ = fbR_ = fbLpL_ = fbLpR_ = dcxL_ = dcxR_ = 0.0f;
        env_ = envF_ = envS_ = hpEnv_ = fullEnv_ = lpx_ = 0.0f;
        dynCv_ = pitchCv_ = riseCv_ = 0.0f; holdLeft_ = 0.0f; gateLeft_ = 0.0f; aboveFor_ = 0.0f; xs_ = 0.0f;
        lvlS_ = depS_ = fbS_ = -1.0f; bypassS_ = -1.0f;
        pf_.reset(); silentFor_ = 10.0f; since_ = 0.0f; nInt_ = 0;
        calPeak_ = -80.0f; calSum_ = 0.0f; calN_ = 0; prevCal_ = prevCenter_ = prevTrack_ = false;
        capSum_ = 0.0f; capN_ = 0;
        hum_ = 0.0f; wander_ = 0.0f; wanderT_ = 0.0f; wetPrevL_ = wetPrevR_ = 0.0f; rotLeft_ = 0;
        pitchNote = 60.0f;
    }
    void set(const Settings& s) { s_ = s; }

    void process(const float* inL, const float* inR, float* outL, float* outR, int n)
    {
        int pos = 0;
        while (pos < n)
        {
            const int m = std::min(kCtl, n - pos);
            control(m);
            audio(inL + pos, inR + pos, outL + pos, outR + pos, m);
            pos += m;
        }
        publish();
    }

private:
    // ---- control rate -----------------------------------------------------------------------------------------
    static float cvSrc(int src, float dyn, float pit) { return src == 1 ? dyn : (src == 2 ? pit : 0.0f); }

    float applyCv(float mainN, float attV, int patch, float extLfo)
    {
        if (!s_.autoOn || patch == 0) return mainN;
        const float att = attOf(attV);
        switch (s_.autoMode)
        {
            case kAlt:
            {
                const float alt = (att + 1.0f) * 0.5f;
                return clamp01(alt + (mainN - alt) * cvSrc(patch, dynCv_, pitchCv_));
            }
            case kExt:
            {
                if (att == 0.0f) return mainN;
                const float a = std::fabs(att);
                const float c = att < 0.0f ? dynCv_ : std::fabs(pitchCv_);
                const float duck = 1.0f - c, gate = c;
                const float k = a < 0.5f ? 1.0f + (duck - 1.0f) * (a / 0.5f) : duck + (gate - duck) * ((a - 0.5f) / 0.5f);
                return clamp01(mainN + extLfo * k * 0.5f);
            }
            default:
                return clamp01(mainN + cvSrc(patch, dynCv_, pitchCv_) * att);
        }
    }

    void dynamicsControl(float dt)
    {
        const float db = 20.0f * std::log10(std::max(1e-6f, env_));
        const float top = calDb(s_.inputCal);
        const float range = 36.0f;
        dynPos = clamp01((db - (top - range)) / range);
        const float th = clamp01(s_.dynamics / 127.0f);
        const float x = std::max(0.0f, (dynPos - th) / std::max(0.08f, 1.0f - th));
        const bool above = dynPos > th && dynPos > 0.02f;
        // an onset: the fast follower jumps clear of the slow one
        const bool onset = envF_ > 1.7f * envS_ + 0.004f;
        const float rel = s_.release;
        const bool follow = std::fabs(rel - 64.0f) < 2.5f;
        float target = dynCv_;
        switch (s_.dynMode)
        {
            case kFast:
            {
                if (follow) { target = x; break; }
                const bool rising = x > xs_ * 1.02f + 0.004f;
                if (rising) { target = std::max(dynCv_, x); holdLeft_ = rel > 64.0f ? releaseHoldSec(rel) : 0.0f; }
                else if (rel < 64.0f) target = dynCv_ * std::exp(-dt / releaseFastSec(rel));
                else
                {
                    if (onset && rel >= 126.0f) target = x;
                    if (holdLeft_ > 0.0f) holdLeft_ -= dt;
                    else if (rel < 126.0f) target = dynCv_ * std::exp(-dt / 0.35f);
                }
                break;
            }
            case kRise:
            {
                const float fall = follow ? 0.35f : (rel < 64.0f ? releaseFastSec(rel) * 0.5f : 0.35f * (rel >= 126.0f ? 1e6f : std::pow(40.0f, (rel - 64.0f) / 62.0f)));
                riseCv_ += x * dt * 1.2f;
                riseCv_ = std::min(1.0f, riseCv_);
                if (!above || x <= 0.0f) riseCv_ *= std::exp(-dt / std::max(0.01f, fall));
                else riseCv_ = std::max(riseCv_, 0.0f);
                target = riseCv_;
                break;
            }
            default:   // kGate
            {
                const float hold = follow ? 0.0f : (rel > 64.0f ? releaseHoldSec(rel) : 0.0f);
                const float onMax = rel < 64.0f ? 0.02f + 1.0f * std::pow(rel / 64.0f, 2.0f) : 1e9f;
                if (above)
                {
                    aboveFor_ += dt;
                    gateLeft_ = hold;
                    target = aboveFor_ < onMax ? 1.0f : 0.0f;
                }
                else
                {
                    aboveFor_ = 0.0f;
                    if (gateLeft_ > 0.0f) { gateLeft_ -= dt; target = 1.0f; } else target = 0.0f;
                }
                break;
            }
        }
        xs_ += (x - xs_) * (1.0f - std::exp(-dt / 0.02f));
        const float k = s_.dynMode == kGate ? 1.0f - std::exp(-dt / 0.002f) : (target > dynCv_ ? 1.0f - std::exp(-dt / 0.001f) : 1.0f);
        dynCv_ += (target - dynCv_) * k;
        dynCv_ = clamp01(dynCv_);
        dynCv = dynCv_;
        // onset timing for TRACK TEMPO
        since_ += dt;
        if (onset && dynPos > 0.12f && since_ > 0.14f)
        {
            if (since_ < 2.5f)
            {
                if (nInt_ < 4) iv_[nInt_++] = since_;
                else { for (int q = 0; q < 3; ++q) iv_[q] = iv_[q + 1]; iv_[3] = since_; }
            }
            else nInt_ = 0;
            since_ = 0.0f;
        }
    }

    void pitchControl(float dt)
    {
        pitchValid = pf_.valid;
        if (pf_.valid) { silentFor_ = 0.0f; pitchNote = pf_.note; } else silentFor_ += dt;
        const float centre = s_.centerNote;
        const float d = pitchNote - centre;
        const float u = (s_.pitch - 64.0f) / 64.0f;
        float target = pitchCv_, cursor = 5.0f;
        const float full = fullEnv_ > 1e-5f ? fullEnv_ : 1e-5f;
        bright = clamp01(hpEnv_ / full);
        switch (s_.pitchMode)
        {
            case kNote:
            {
                const float a = std::fabs(u);
                const float ds = u >= 0.0f ? d : -d;           // semitones towards the zone's side
                float z;
                if (a < 0.15f) z = clamp01(1.0f - (std::fabs(d) - 0.55f) / 0.4f);
                else if (a < 0.5f)
                {
                    const float w = 1.0f + 5.0f * (a - 0.15f) / 0.35f;
                    z = clamp01(1.0f - (std::fabs(d) - w) / 0.5f);
                }
                else if (a < 0.85f)
                {
                    const float range = 12.0f - 9.0f * (a - 0.5f) / 0.35f;
                    z = ds < -0.5f ? 0.0f : clamp01(ds / range);
                }
                else z = ds >= -0.5f ? 1.0f : 0.0f;
                target = (pf_.valid || silentFor_ < 0.25f) ? z : 0.0f;
                cursor = 5.0f + d / 2.4f;
                break;
            }
            case kTone:
            {
                const float ref = clamp01(s_.toneCal / 127.0f);
                const float gain = 3.0f + 10.0f * std::fabs(u);
                const float diff = (bright - ref) * (u >= 0.0f ? 1.0f : -1.0f);
                target = dynPos > 0.04f ? clamp01(diff * gain) : 0.0f;
                cursor = bright * 10.0f / 0.8f;
                break;
            }
            default:
            {
                const float v = d / 12.0f * voltsPerOct(s_.pitch);
                target = std::max(-1.0f, std::min(1.0f, v / 5.0f));   // holds the last note when the string is silent
                cursor = 5.0f + d / 2.4f;
                break;
            }
        }
        const float tau = rampSec(s_.ramp);
        pitchCv_ += (target - pitchCv_) * (tau <= 0.0f ? 1.0f : 1.0f - std::exp(-dt / tau));
        pitchCv = pitchCv_;
        cursor_ = std::min(10.0f, std::max(0.0f, cursor));
        outside_ = (cursor < -0.5f || cursor > 10.5f);
    }

    void control(int m)
    {
        const float dt = (float)m / fs_;
        pf_.work(m);
        dynamicsControl(dt);
        pitchControl(dt);
        // calibration / centre capture / track tempo (the three "hold + play" keys)
        if (s_.cal)
        {
            const float db = 20.0f * std::log10(std::max(1e-6f, env_));
            if (!prevCal_) { calPeak_ = -80.0f; calSum_ = 0.0f; calN_ = 0; }
            calPeak_ = std::max(calPeak_, db);
            if (dynPos > 0.05f) { calSum_ += bright; ++calN_; }
        }
        else if (prevCal_)
        {
            if (calPeak_ > -60.0f)
            {
                pub.calDbVal.store(std::min(0.0f, calPeak_), std::memory_order_relaxed);
                pub.calTone.store(calN_ > 0 ? calSum_ / (float)calN_ : 0.3f, std::memory_order_relaxed);
                pub.calSeq.fetch_add(1, std::memory_order_release);
            }
        }
        prevCal_ = s_.cal;
        if (s_.center)
        {
            if (!prevCenter_) { capSum_ = 0.0f; capN_ = 0; }
            if (pf_.valid && dynPos > 0.04f) { capSum_ += pf_.note; ++capN_; }
        }
        else if (prevCenter_ && capN_ > 0)
        {
            pub.capNote.store(capSum_ / (float)capN_, std::memory_order_relaxed);
            pub.centerSeq.fetch_add(1, std::memory_order_release);
        }
        prevCenter_ = s_.center;
        if (s_.track)
        {
            if (!prevTrack_) { nInt_ = 0; }
            if (nInt_ >= 2)
            {
                float sum = 0.0f; int k = 0;
                for (int i = 0; i < std::min(nInt_, 4); ++i) { sum += iv_[i]; ++k; }
                const float meanT = sum / (float)k;
                pub.trackHzVal.store(1.0f / std::max(0.05f, meanT), std::memory_order_relaxed);
                pub.trackSeq.fetch_add(1, std::memory_order_release);
            }
        }
        prevTrack_ = s_.track;

        // ---- extern LFO and the patch bay ----------------------------------------------------------------------
        extPhase_ += (double)extLfoHz(s_.extRate) * dt;
        extPhase_ -= std::floor(extPhase_);
        const float ext = sinLook((float)extPhase_);
        const float bleed = s_.bend ? s_.bShort / 127.0f * 0.5f * (dynCv_ - 0.35f) : 0.0f;   // SHORT: the DYN CV leaks into every parameter
        const bool bnd = s_.bend;
        auto bl = [&](float v) { return bnd ? clamp01(v + bleed * 2.0f) : v; };
        const float lvlN = bl(applyCv(n127(s_.fxLevel), s_.levelAuto, s_.patch[0], ext));
        const float rateN = bl(applyCv(n127(s_.rate), s_.rateAuto, s_.patch[1], ext));
        const float depN = bl(applyCv(n127(s_.depth), s_.depthAuto, s_.patch[2], ext));
        const float fbN = bl(applyCv(n127(s_.feedback), s_.fbAuto, s_.patch[3], ext));
        const float att[4] = { attOf(s_.levelAuto), attOf(s_.rateAuto), attOf(s_.depthAuto), attOf(s_.fbAuto) };
        for (int i = 0; i < 4; ++i)
            cvShow_[i] = (s_.autoOn && s_.patch[i] != 0) ? std::max(-1.0f, std::min(1.0f, cvSrc(s_.patch[i], dynCv_, pitchCv_) * (att[i] == 0.0f ? 1.0f : att[i]))) : 0.0f;
        lvlT_ = lvlN; depT_ = depN; fbT_ = fbGain(fbN);
        if (lvlS_ < 0.0f) { lvlS_ = lvlT_; depS_ = depT_; fbS_ = fbT_; }
        // rate
        float hz = rateHz(rateN * 127.0f);
        if (s_.syncActive && s_.sync)
        {
            const float base = rateHz(n127(s_.rate) * 127.0f);
            const float syncHz = (float)(s_.bpm / 60.0) * syncMul(s_.syncDiv);
            hz = base > 0.0f ? syncHz * (hz / base) : syncHz;
            if (rateN * 127.0f < 0.5f) hz = 0.0f;
        }
        if (s_.bend && s_.bWander > 0.0f)
        {
            wanderT_ += dt;
            if (wanderT_ > 0.05f) { wanderT_ = 0.0f; wanderTarget_ = bendRng_.next(); }
            wander_ += (wanderTarget_ - wander_) * 0.08f;
        }
        curRateHz = hz;
        rateInc_ = (double)hz / fs_;
        static_ = hz <= 0.0f;
        // bypass fade target
        bypassT_ = s_.on ? 0.0f : 1.0f;
        if (bypassS_ < 0.0f) bypassS_ = bypassT_;
        lvlG_ = levelGain(s_.level);
        const float trim[3] = { 1.0f, 0.562f, 0.316f };
        trim_ = trim[std::min(2, std::max(0, s_.inputLevel))];
    }

    float sinLook(float ph) const   // ph 0..1
    {
        const float f = ph * 1024.0f; const int i = (int)f; const float fr = f - (float)i;
        return sinTab_[i & 1023] + (sinTab_[(i & 1023) + 1] - sinTab_[i & 1023]) * fr;
    }
    float wave(float ph) const
    {
        ph -= std::floor(ph);
        switch (s_.shape)
        {
            case kSaw: return 2.0f * ph - 1.0f;
            case kRamp: return 1.0f - 2.0f * ph;
            default: return sinLook(ph);
        }
    }

    // ---- audio rate ------------------------------------------------------------------------------------------
    void audio(const float* inL, const float* inR, float* outL, float* outR, int m)
    {
        const Voicing vo = voicing(s_.algo);
        const int nv = vo.voices;
        const bool inMode = s_.levelMode == kIn, wetMode = s_.levelMode == kWet;
        const bool bnd = s_.bend;
        const float wOff = s_.width / 127.0f * 0.25f;
        const float stepV = 1.0f / (float)nv;
        const float makeup = nv == 3 ? 1.12f : 1.0f;
        gDry_ = std::cos(lvlS_ * kPi * 0.5f); gWet_ = std::sin(lvlS_ * kPi * 0.5f);   // MIX: equal power
        for (int i = 0; i < m; ++i)
        {
            const float l = inL[i], r = inR[i];
            // ---- trackers (mono sum, scaled by the input-level headroom)
            const float x = 0.5f * (l + r);
            const float ax = std::fabs(x), axT = ax * trim_;      // the DYN bar sees the signal after the input-level headroom
            env_ += (axT > env_ ? envAttack_ : envRelease_) * (axT - env_);
            envF_ += fastA_ * (axT - envF_);
            envS_ += slowA_ * (axT - envS_);
            lpx_ += hpA_ * (x - lpx_);
            hpEnv_ += brA_ * (std::fabs(x - lpx_) - hpEnv_);
            fullEnv_ += brA_ * (ax - fullEnv_);
            pf_.push(x);
            // ---- smoothing
            lvlS_ += smA_ * (lvlT_ - lvlS_);
            depS_ += smA_ * (depT_ - depS_);
            fbS_ += smA_ * (fbT_ - fbS_);
            bypassS_ += 0.008f * (bypassT_ - bypassS_);
            if (std::fabs(bypassT_ - bypassS_) < 1e-4f) bypassS_ = bypassT_;
            // ---- LFO
            phase_ += rateInc_;
            if (phase_ >= 1.0) phase_ -= std::floor(phase_);
            // ---- engine input
            const float inAmt = (inMode || wetMode) ? lvlS_ : 1.0f;
            float eL = l * inAmt + fbL_, eR = r * inAmt + fbR_;
            if (bnd)
            {
                eL += wetPrevL_ * s_.bLeak * 0.0039f; eR += wetPrevR_ * s_.bLeak * 0.0039f;
                if (s_.bHum > 0.0f)
                {
                    hum_ += 60.0f / fs_; if (hum_ >= 1.0f) hum_ -= 1.0f;
                    const float h = (sinLook(hum_) + 0.5f * sinLook(std::fmod(hum_ * 2.0f, 1.0f))) * 0.0004f * s_.bHum;
                    eL += h; eR += h;
                }
                if (s_.bStarve > 0.0f) { const float q = std::pow(2.0f, 14.0f - 9.0f * s_.bStarve / 127.0f); eL = std::floor(eL * q + 0.5f) / q; eR = std::floor(eR * q + 0.5f) / q; }
                if (s_.bRot > 0.0f)
                {
                    if (rotLeft_ > 0) { eL = -eL; --rotLeft_; }                     // a stray bit: a run of stored samples flips sign
                    else if (bendRng_.uni() < s_.bRot * 0.00002f) rotLeft_ = 40 + (int)(bendRng_.uni() * 400.0f);
                }
                const int w = s_.bWord;
                if (w > 0) { const float q = w == 1 ? 2048.0f : 128.0f; eL = std::floor(eL * q + 0.5f) / q; eR = std::floor(eR * q + 0.5f) / q; }
            }
            if (bnd) { eL = knee(eL); eR = knee(eR); }
            bufL_[wp_] = eL; bufR_[wp_] = eR;
            // ---- voices
            float wL = 0.0f, wR = 0.0f;
            const float dep = depS_;
            float wander = 0.0f;
            if (bnd && s_.bWander > 0.0f) wander = wander_ * s_.bWander * 0.0236f;   // up to ~3 ms of drift
            for (int v = 0; v < nv; ++v)
            {
                const float po = (float)v * stepV;
                const float stat = v == 0 ? 1.0f : -0.5f;            // RATE 0: the voices stop where a sine would have them
                float lfoL = static_ ? stat : wave((float)phase_ + po);
                float lfoR = static_ ? stat : wave((float)phase_ + po + wOff);
                if (!lfoInit_) { lfoS_[v][0] = lfoL; lfoS_[v][1] = lfoR; if (v == nv - 1) lfoInit_ = true; }
                lfoS_[v][0] += lfoLp_ * (lfoL - lfoS_[v][0]);
                lfoS_[v][1] += lfoLp_ * (lfoR - lfoS_[v][1]);
                float dmsL = vo.centre + vo.swing * dep * lfoS_[v][0] + wander;
                float dmsR = vo.centre + vo.swing * dep * lfoS_[v][1] + wander;
                float dL = std::max(2.0f, dmsL * 0.001f * fs_), dR = std::max(2.0f, dmsR * 0.001f * fs_);
                if (v == 0) curDelayMs = dmsL;
                voiceMs[v] = dmsL;
                float pl = (float)wp_ - dL, pr = (float)wp_ - dR;
                int il = (int)std::floor(pl), ir = (int)std::floor(pr);
                wL += hermite(bufL_, il, pl - (float)il);
                wR += hermite(bufR_, ir, pr - (float)ir);
            }
            wL *= stepV * makeup; wR *= stepV * makeup;
            wp_ = (wp_ + 1) & kMask;
            // ---- feedback loop: low-pass, DC block, knee
            fbLpL_ += lpFb_ * (wL - fbLpL_); fbLpR_ += lpFb_ * (wR - fbLpR_);
            float yL = fbLpL_ - dcxL_; dcxL_ += dcA_ * yL;
            float yR = fbLpR_ - dcxR_; dcxR_ += dcA_ * yR;
            float kL = knee(yL), kR = knee(yR);
            float fg = fbS_;
            if (bnd && s_.bStarve > 0.0f) fg *= 1.0f - 0.3f * s_.bStarve / 127.0f;
            fbL_ = dn(kL * fg); fbR_ = dn(kR * fg);
            wetPrevL_ = wL; wetPrevR_ = wR;
            // ---- output stage
            float oL, oR;
            if (s_.levelMode == kMix) { oL = l * gDry_ + wL * gWet_; oR = r * gDry_ + wR * gWet_; }
            else if (inMode) { oL = l + wL; oR = r + wR; }
            else { oL = wL; oR = wR; }
            oL = oL * (1.0f - bypassS_) + l * bypassS_;
            oR = oR * (1.0f - bypassS_) + r * bypassS_;
            outL[i] = oL * lvlG_; outR[i] = oR * lvlG_;
        }
    }

    void publish()
    {
        pub.dynPos.store(dynPos, std::memory_order_relaxed);
        pub.dynCv.store(dynCv_, std::memory_order_relaxed);
        pub.pitCursor.store(pf_.valid || s_.pitchMode == kTone || silentFor_ < 1.0f ? cursor_ + (outside_ ? 0.25f : 0.0f) : -1.0f, std::memory_order_relaxed);
        pub.pitCv.store(pitchCv_, std::memory_order_relaxed);
        for (int i = 0; i < 4; ++i) pub.cvIn[i].store(cvShow_[i], std::memory_order_relaxed);
        pub.rateHz.store(curRateHz, std::memory_order_relaxed);
        pub.bright.store(bright, std::memory_order_relaxed);
    }

    // ---- state ---------------------------------------------------------------------------------------------
    Settings s_;
    float fs_ = 48000.0f;
    float sinTab_[1025];
    float bufL_[kBuf] = {}, bufR_[kBuf] = {};
    int wp_ = 0;
    double phase_ = 0.0, extPhase_ = 0.0, rateInc_ = 0.0;
    bool static_ = false;
    float lfoS_[3][2] = {};
    bool lfoInit_ = false;
    float gDry_ = 1.0f, gWet_ = 0.0f;
    float fbL_ = 0, fbR_ = 0, fbLpL_ = 0, fbLpR_ = 0, dcxL_ = 0, dcxR_ = 0;
    float lpFb_ = 0.5f, dcA_ = 0.001f, lfoLp_ = 0.3f, smA_ = 0.005f;
    float envAttack_ = 0.03f, envRelease_ = 0.0005f, slowA_ = 0.0001f, fastA_ = 0.005f, brA_ = 0.001f, hpA_ = 0.2f;
    float env_ = 0, envF_ = 0, envS_ = 0, hpEnv_ = 0, fullEnv_ = 0, lpx_ = 0;
    float dynCv_ = 0, pitchCv_ = 0, riseCv_ = 0, holdLeft_ = 0, gateLeft_ = 0, aboveFor_ = 0, xs_ = 0;
    float lvlT_ = 0.5f, depT_ = 0.5f, fbT_ = 0.0f, lvlS_ = -1, depS_ = -1, fbS_ = -1, bypassS_ = 1.0f, bypassT_ = 0.0f, lvlG_ = 1.0f, trim_ = 1.0f;
    float cvShow_[4] = {};
    float cursor_ = 5.0f; bool outside_ = false;
    float silentFor_ = 10.0f, since_ = 0.0f, iv_[4] = {}; int nInt_ = 0;
    float calPeak_ = -80, calSum_ = 0; int calN_ = 0; bool prevCal_ = false, prevCenter_ = false, prevTrack_ = false;
    float capSum_ = 0; int capN_ = 0;
    // bends
    Rng bendRng_{ 0xB3A7u };
    float hum_ = 0, wander_ = 0, wanderT_ = 0, wanderTarget_ = 0, wetPrevL_ = 0, wetPrevR_ = 0;
    int rotLeft_ = 0;
    PitchFinder pf_;
};

}  // namespace ch
