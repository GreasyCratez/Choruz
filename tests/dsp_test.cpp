// dsp_test.cpp - Choruz engine tests and measurements (no framework). Exit code 0 = all pass.
#include "choruz_engine.h"
#include "choruz_map.h"

#include <chrono>
#include <cstdio>
#include <functional>
#include <vector>

using namespace chp;
static int fails = 0;
#define CHECK(c, ...) do { if (!(c)) { ++fails; std::printf("FAIL: "); std::printf(__VA_ARGS__); std::printf("\n"); } } while (0)
static float FS = 48000.0f;

static ch::Settings init() { float v[kNumParams]; for (int i = 0; i < kNumParams; ++i) v[i] = kDef[i]; return toSettings(v); }
static ch::Settings progSettings(const ProgDef& pd)
{
    float v[kNumParams]; for (int i = 0; i < kNumParams; ++i) v[i] = kDef[i];
    for (const KV& x : pd.kv) v[x.p] = x.v;
    return toSettings(v);
}

// "wet only, nothing automated": the modulated delay by itself
static ch::Settings wetOnly()
{
    ch::Settings s = init();
    s.levelMode = ch::kWet; s.fxLevel = 127; s.feedback = 0; s.autoOn = false; s.depth = 0; s.rate = 0; s.level = 64; s.width = 0;
    return s;
}

struct Stereo { std::vector<float> l, r; };
static Stereo run(ch::Engine& e, const ch::Settings& s, const std::vector<float>& in, int blk = 128, const std::function<void(size_t)>& cb = nullptr)
{
    Stereo o; o.l.resize(in.size()); o.r.resize(in.size());
    for (size_t p = 0; p < in.size(); p += (size_t)blk)
    {
        const int n = (int)std::min((size_t)blk, in.size() - p);
        e.set(s);
        e.process(&in[p], &in[p], &o.l[p], &o.r[p], n);
        if (cb) cb(p + (size_t)n);
    }
    return o;
}
static std::vector<float> sine(double f, double sec, float a = 0.5f)
{
    std::vector<float> v((size_t)(sec * FS));
    for (size_t i = 0; i < v.size(); ++i) v[i] = a * (float)std::sin(2.0 * 3.14159265358979 * f * (double)i / FS);
    return v;
}
static double rms(const std::vector<float>& v, size_t a, size_t b)
{
    double s = 0; for (size_t i = a; i < b; ++i) s += (double)v[i] * v[i];
    return std::sqrt(s / (double)(b - a));
}
static bool finite(const std::vector<float>& v, float lim = 1.0001f)
{
    for (float x : v) if (!std::isfinite(x) || std::fabs(x) > lim) return false;
    return true;
}
static std::vector<float> noise(double sec, float a = 0.4f)
{
    ch::Rng r(77); std::vector<float> v((size_t)(sec * FS)); for (auto& x : v) x = a * r.next(); return v;
}
static std::vector<float> saw(double f, double sec, float a = 0.4f)
{
    std::vector<float> v((size_t)(sec * FS));
    double ph = 0;
    for (size_t i = 0; i < v.size(); ++i)
    {
        const double env = std::exp(-(double)i / FS * 1.5);
        v[i] = a * (float)env * (float)(2.0 * ph - 1.0); ph += f / FS; if (ph >= 1.0) ph -= 1.0;
    }
    return v;
}
// a tone burst: silence, tone for `on` seconds, silence
static std::vector<float> burst(double f, double amp, double pre, double on, double post)
{
    std::vector<float> v((size_t)((pre + on + post) * FS), 0.0f);
    for (size_t i = (size_t)(pre * FS); i < (size_t)((pre + on) * FS); ++i) v[i] = (float)amp * (float)std::sin(2.0 * 3.14159265358979 * f * (double)i / FS);
    return v;
}
static double goertzel(const std::vector<float>& x, size_t a, size_t b, double f)
{
    double re = 0, im = 0;
    for (size_t i = a; i < b; ++i) { const double w = 2.0 * 3.14159265358979 * f * (double)i / FS; re += x[i] * std::cos(w); im -= x[i] * std::sin(w); }
    return std::sqrt(re * re + im * im) / (double)(b - a) * 2.0;
}
static double db(double x) { return 20.0 * std::log10(std::max(1e-12, x)); }
static double noteHz(double n) { return 440.0 * std::pow(2.0, (n - 69.0) / 12.0); }

// impulse response peak: delay in ms
static double impulseDelayMs(const ch::Settings& s)
{
    ch::Engine e; std::vector<float> in((size_t)(0.2 * FS), 0.0f); in[100] = 0.5f;
    const auto o = run(e, s, in, 16);
    size_t best = 0; for (size_t i = 0; i < o.l.size(); ++i) if (std::fabs(o.l[i]) > std::fabs(o.l[best])) best = i;
    return ((double)best - 100.0) / FS * 1000.0;
}

int main()
{
    // ---- value maps against the maker's numbers ---------------------------------------------------------------------
    CHECK(ch::rateHz(0) == 0.0f && std::fabs(ch::rateHz(127) - 819.16f) < 0.2f && ch::rateHz(1) > 0.049f && ch::rateHz(1) < 0.051f, "rate map");
    CHECK(std::fabs(ch::rateKnobOf(ch::rateHz(77)) - 77.0f) < 0.5f && std::fabs(ch::rateKnobOf(ch::rateHz(30)) - 30.0f) < 0.5f, "rate inverse");
    CHECK(ch::attOf(63) == 0.0f && ch::attOf(64) == 0.0f && ch::attOf(0) < -0.99f && ch::attOf(127) > 0.99f, "attenuverter map");
    CHECK(ch::third(0) == 0 && ch::third(42) == 0 && ch::third(43) == 1 && ch::third(84) == 1 && ch::third(85) == 2, "CC thirds");
    CHECK(std::fabs(ch::voltsPerOct(0) - 0.2f) < 0.01f && std::fabs(ch::voltsPerOct(64) - 1.0f) < 0.01f && std::fabs(ch::voltsPerOct(127) - 6.0f) < 0.05f, "V/oct scaling");
    CHECK(ch::levelGain(0) == 0.0f && std::fabs(ch::levelGain(64) - 1.0f) < 1e-5f, "level map");
    std::printf("MEASURE rate map: knob 1 = %.3f Hz, 64 = %.2f Hz, 127 = %.2f Hz\n", ch::rateHz(1), ch::rateHz(64), ch::rateHz(127));

    // ---- LFO rate at RATE min / noon / max (a zero-crossing count of the delay time) --------------------------------------
    for (float rv : { 1.0f, 64.0f, 100.0f })
    {
        ch::Engine e; ch::Settings s = wetOnly(); s.rate = rv; s.depth = 127; s.shape = ch::kSine;
        const double sec = rv < 10 ? 60.0 : 6.0;
        std::vector<float> in((size_t)(sec * FS), 0.0f);
        std::vector<double> tr;
        run(e, s, in, 16, [&](size_t) { tr.push_back(e.curDelayMs); });
        double mean = 0; for (double d : tr) mean += d; mean /= (double)tr.size();
        int cross = 0; double t0 = 0, t1 = 0;
        for (size_t i = 1; i < tr.size(); ++i) if (tr[i - 1] < mean && tr[i] >= mean) { if (cross == 0) t0 = (double)i; t1 = (double)i; ++cross; }
        const double hz = cross > 1 ? (cross - 1) / ((t1 - t0) * 16.0 / FS) : 0.0;
        std::printf("MEASURE LFO at RATE %.0f: %.3f Hz (map %.3f)\n", rv, hz, ch::rateHz(rv));
        CHECK(std::fabs(hz - ch::rateHz(rv)) < std::max(0.03, 0.03 * ch::rateHz(rv)), "LFO rate %.3f vs %.3f", hz, ch::rateHz(rv));
    }
    {   // RATE max 819.16 Hz: FM sidebands round a 1 kHz tone
        ch::Engine e; ch::Settings s = wetOnly(); s.rate = 127; s.depth = 20; s.algo = ch::kFlange;
        const auto o = run(e, s, sine(1000.0, 2.0, 0.4f));
        const double sb = goertzel(o.l, 24000, 96000, 1000.0 + 819.16), car = goertzel(o.l, 24000, 96000, 1000.0);
        ch::Engine e0; ch::Settings s0 = s; s0.rate = 0; const auto o0 = run(e0, s0, sine(1000.0, 2.0, 0.4f));
        const double sb0 = goertzel(o0.l, 24000, 96000, 1000.0 + 819.16);
        std::printf("MEASURE audio-rate RATE: +819 Hz sideband %.1f dB below the carrier (static: %.1f dB)\n", db(car) - db(sb), db(car) - db(sb0));
        CHECK(db(car) - db(sb) < 40.0 && db(sb0) < db(sb) - 20.0, "audio-rate sideband");
    }

    // ---- delay ranges per algorithm -----------------------------------------------------------------------------------------
    for (int algo = 0; algo < 3; ++algo)
    {
        ch::Engine e; ch::Settings s = wetOnly(); s.algo = algo; s.rate = 70; s.depth = 127;
        std::vector<float> in((size_t)(4.0 * FS), 0.0f);
        double lo = 1e9, hi = -1e9;
        run(e, s, in, 16, [&](size_t p) { if (p > 24000) for (int v = 0; v < ch::voicing(algo).voices; ++v) { lo = std::min(lo, (double)e.voiceMs[v]); hi = std::max(hi, (double)e.voiceMs[v]); } });
        const ch::Voicing vo = ch::voicing(algo);
        std::printf("MEASURE %s delay range at DEPTH max: %.2f .. %.2f ms\n", algo == 0 ? "chorus" : algo == 1 ? "ensemble" : "flange", lo, hi);
        CHECK(std::fabs(lo - (vo.centre - vo.swing)) < 0.3 && std::fabs(hi - (vo.centre + vo.swing)) < 0.3, "delay range algo %d", algo);
    }
    {   // static delay: RATE 0, DEPTH sets it (impulse response)
        for (float dv : { 0.0f, 64.0f, 127.0f })
        {
            ch::Settings s = wetOnly(); s.algo = ch::kFlange; s.depth = dv;
            const double d = impulseDelayMs(s), want = 3.15 + 2.85 * dv / 127.0;
            std::printf("MEASURE static flange at DEPTH %.0f: %.2f ms (want %.2f)\n", dv, d, want);
            CHECK(std::fabs(d - want) < 0.08, "static delay %.2f vs %.2f", d, want);
        }
    }
    {   // ensemble: three voices 120 degrees apart
        ch::Engine e; ch::Settings s = wetOnly(); s.algo = ch::kEnsemble; s.rate = 60; s.depth = 127;
        std::vector<float> in((size_t)(6.0 * FS), 0.0f);
        std::vector<double> t[3]; double prev[3] = { 0, 0, 0 };
        run(e, s, in, 16, [&](size_t p)
        {
            for (int v = 0; v < 3; ++v) { if (p > 48000 && prev[v] < 20.0 && e.voiceMs[v] >= 20.0) t[v].push_back((double)p / FS); prev[v] = e.voiceMs[v]; }
        });
        const double T = 1.0 / ch::rateHz(60);
        auto ph = [&](int a) { double d = std::fmod(t[a].empty() ? 0.0 : t[a][t[a].size() / 2] - t[0][t[0].size() / 2] + 10 * T, T) / T; return d; };
        const double p1 = ph(1), p2 = ph(2);
        std::printf("MEASURE ensemble voice phases: %.3f / %.3f of a cycle (want 1/3 apart)\n", p1, p2);
        const bool ok = !t[0].empty() && !t[1].empty() && !t[2].empty() && ((std::fabs(p1 - 1.0 / 3.0) < 0.03 && std::fabs(p2 - 2.0 / 3.0) < 0.03) || (std::fabs(p1 - 2.0 / 3.0) < 0.03 && std::fabs(p2 - 1.0 / 3.0) < 0.03));
        CHECK(ok, "ensemble phases");
    }

    // ---- mix modes ------------------------------------------------------------------------------------------------------------
    {
        std::vector<float> in((size_t)(0.2 * FS), 0.0f); in[100] = 0.5f;
        auto level0 = [&](int mode, float lv) { ch::Engine e; ch::Settings s = wetOnly(); s.levelMode = mode; s.fxLevel = lv; s.depth = 0; const auto o = run(e, s, in, 16); return (double)o.l[100]; };
        std::printf("MEASURE mix modes, dry impulse at the output: IN %.3f, WET %.3f, MIX(100%%) %.3f, MIX(0) %.3f\n", level0(ch::kIn, 127), level0(ch::kWet, 127), level0(ch::kMix, 127), level0(ch::kMix, 0));
        CHECK(std::fabs(level0(ch::kIn, 127) - 0.5) < 1e-4 && std::fabs(level0(ch::kWet, 127)) < 1e-4 && std::fabs(level0(ch::kMix, 127)) < 1e-4, "dry path of the level modes");
        // IN: LEVEL is the amount sent into the engine (the wet scales, the dry does not)
        auto wetPeak = [&](float lv) { ch::Engine e; ch::Settings s = wetOnly(); s.levelMode = ch::kIn; s.fxLevel = lv; const auto o = run(e, s, in, 16); double m = 0; for (size_t i = 300; i < o.l.size(); ++i) m = std::max(m, (double)std::fabs(o.l[i])); return m; };
        std::printf("MEASURE IN mode wet amount: LEVEL 127 -> %.3f, 64 -> %.3f, 0 -> %.3f\n", wetPeak(127), wetPeak(64), wetPeak(0));
        CHECK(wetPeak(127) > 0.45 && wetPeak(0) < 1e-4 && std::fabs(wetPeak(64) / wetPeak(127) - 0.504) < 0.03, "IN mode amount");
        ch::Engine e; ch::Settings s = init(); s.fxLevel = 0; s.autoOn = false; const auto sg = saw(220, 1.0); const auto o = run(e, s, sg);
        bool same = true; for (size_t i = 0; i < sg.size(); ++i) if (o.l[i] != sg[i] || o.r[i] != sg[i]) { same = false; break; }
        CHECK(same, "MIX at 0 is not bit-exact dry");
        ch::Engine e2; s.on = false; s.fxLevel = 100; const auto o2 = run(e2, s, sg);
        same = true; for (size_t i = 0; i < sg.size(); ++i) if (o2.l[i] != sg[i]) { same = false; break; }
        CHECK(same, "bypass is not bit-exact dry");
    }

    // ---- feedback bounded, silence stays silent ------------------------------------------------------------------------------------
    {
        for (int algo : { 0, 2 })
        {
            ch::Engine e; ch::Settings s = init(); s.algo = algo; s.feedback = 127; s.rate = 30; s.depth = 100; s.levelMode = ch::kWet; s.fxLevel = 127; s.autoOn = false;
            auto in = noise(2.0, 0.6f); in.resize((size_t)(60.0 * FS), 0.0f);
            const auto o = run(e, s, in);
            float pk = 0; for (size_t i = 5 * 48000; i < o.l.size(); ++i) { pk = std::max(pk, std::max(std::fabs(o.l[i]), std::fabs(o.r[i]))); if (!std::isfinite(o.l[i])) { pk = 99; break; } }
            std::printf("MEASURE feedback at max (%s), 60 s: peak after 5 s %.3f, sustained rms %.4f at 60 s\n", algo == 0 ? "chorus" : "flange", pk, rms(o.l, o.l.size() - 48000, o.l.size()));
            CHECK(pk < 0.9f && rms(o.l, o.l.size() - 48000, o.l.size()) > 0.05, "feedback runaway or no sustain %.3f", pk);
        }
        ch::Engine e2; const auto z = run(e2, init(), std::vector<float>((size_t)(3 * FS), 0.0f));
        CHECK(rms(z.l, 48000, z.l.size()) < 1e-9, "silent input leaves %.2e", rms(z.l, 48000, z.l.size()));
    }

    // ---- DYN tracker: CV against level in each mode --------------------------------------------------------------------------------
    {
        const double amps[] = { 0.005, 0.02, 0.05, 0.1, 0.2, 0.34 };
        for (int mode = 0; mode < 3; ++mode)
        {
            std::printf("MEASURE DYN %s, threshold 30, release centre:", mode == 0 ? "FAST" : mode == 1 ? "RISE" : "GATE");
            double prev = -1; bool mono = true; double last = 0;
            for (double a : amps)
            {
                ch::Engine e; ch::Settings s = init(); s.dynMode = mode; s.dynamics = 30; s.release = 64; s.autoOn = true;
                const auto in = burst(440.0, a, 0.3, 1.0, 0.3);
                double cv = 0; run(e, s, in, 128, [&](size_t p) { if (p <= (size_t)(1.25 * FS)) cv = e.dynCv; });
                std::printf(" %.0f dB -> %.2f;", db(a), cv);
                if (cv < prev - 0.01) mono = false;
                prev = cv; last = cv;
            }
            std::printf("\n");
            CHECK(mono && last > 0.6, "DYN mode %d not monotonic / not reaching the top (%.2f)", mode, last);
        }
        // onset and release times in FAST
        ch::Engine e; ch::Settings s = init(); s.dynMode = ch::kFast; s.dynamics = 30; s.release = 64;
        const auto in = burst(440.0, 0.34, 0.3, 0.6, 0.8);
        double tOn = -1, tOff = -1; run(e, s, in, 16, [&](size_t p) {
            const double t = (double)p / FS;
            if (tOn < 0 && t > 0.3 && e.dynCv > 0.9) tOn = t - 0.3;
            if (tOff < 0 && t > 0.9 && e.dynCv < 0.1) tOff = t - 0.9; });
        std::printf("MEASURE DYN FAST: rise to 0.9 in %.1f ms, fall to 0.1 in %.0f ms after the note ends\n", tOn * 1000.0, tOff * 1000.0);
        CHECK(tOn > 0 && tOn < 0.03 && tOff > 0 && tOff < 0.4, "FAST timing");
        // RELEASE at the top: the CV holds until the next note
        ch::Settings s2 = s; s2.release = 127;
        ch::Engine e2; double cvEnd = 0; run(e2, s2, burst(440.0, 0.34, 0.3, 0.6, 4.0), 128, [&](size_t p) { if (p == (size_t)(4.8 * FS)) cvEnd = e2.dynCv; });
        // RELEASE low: falls faster than the input while it is still playing
        ch::Settings s3 = s; s3.release = 6;
        ch::Engine e3; double cvLow = 1; run(e3, s3, burst(440.0, 0.34, 0.3, 1.5, 0.2), 128, [&](size_t p) { if (p == (size_t)(1.2 * FS)) cvLow = e3.dynCv; });
        std::printf("MEASURE DYN release: top = %.2f after 4 s of silence, low = %.2f while the note sustains\n", cvEnd, cvLow);
        CHECK(cvEnd > 0.8 && cvLow < 0.3, "release settings");
        // GATE hold
        ch::Settings s4 = s; s4.dynMode = ch::kGate; s4.release = 96;
        ch::Engine e4; double tg = -1; run(e4, s4, burst(440.0, 0.34, 0.3, 0.2, 2.0), 16, [&](size_t p) { const double t = (double)p / FS; if (tg < 0 && t > 0.6 && e4.dynCv < 0.5) tg = t - 0.5; });
        std::printf("MEASURE DYN GATE: held %.2f s after a 0.2 s note at release 96 (formula %.2f s)\n", tg, ch::releaseHoldSec(96));
        CHECK(tg > 0.2 && std::fabs(tg - ch::releaseHoldSec(96)) < 0.15, "gate hold");
    }

    // ---- PITCH tracker: cents error on sines, latency -------------------------------------------------------------------------------
    {
        double worst = 0, worstAbove = 0;
        std::printf("MEASURE pitch tracker (48 kHz), cents error:");
        for (double f : { 82.41, 110.0, 146.83, 196.0, 261.63, 329.63, 440.0, 587.33, 698.46, 880.0, 1000.0 })
        {
            ch::Engine e; ch::Settings s = init();
            const auto in = sine(f, 0.8, 0.3f);
            run(e, s, in, 128);
            const double cents = (e.pitchNote - (69.0 + 12.0 * std::log2(f / 440.0))) * 100.0;
            std::printf(" %.0f Hz %+.1f;", f, cents);
            worst = std::max(worst, std::fabs(cents)); if (f > 500) worstAbove = std::max(worstAbove, std::fabs(cents));
            CHECK(e.pitchValid, "no pitch at %.1f Hz", f);
        }
        std::printf("\n");
        std::printf("MEASURE pitch tracker worst error %.1f cents (above 500 Hz: %.1f)\n", worst, worstAbove);
        CHECK(worst < 35.0, "pitch tracker error %.1f cents", worst);
        // 44.1 kHz
        FS = 44100.0f; ch::Engine e; e.prepare(FS); ch::Settings s = init(); const auto in = sine(196.0, 0.8, 0.3f); run(e, s, in, 128);
        const double c441 = (e.pitchNote - 55.0) * 100.0;
        std::printf("MEASURE pitch tracker at 44.1 kHz, 196 Hz: %+.1f cents\n", c441);
        CHECK(std::fabs(c441) < 25.0, "44.1 kHz pitch");
        FS = 48000.0f;
        // latency: a note starting after silence
        ch::Engine e2; ch::Settings s2 = init(); double lat = -1;
        run(e2, s2, burst(196.0, 0.3, 0.3, 0.8, 0.0), 128, [&](size_t p) { if (lat < 0 && (double)p / FS > 0.3 && e2.pitchValid) lat = (double)p / FS - 0.3; });
        std::printf("MEASURE pitch tracker latency: first note after %.0f ms\n", lat * 1000.0);
        CHECK(lat > 0 && lat < 0.12, "pitch latency");
    }
    {   // NOTE / V/OCT / TONE CV
        auto cvAt = [&](ch::Settings s, double f, double a = 0.3, bool noiseSrc = false)
        {
            ch::Engine e; std::vector<float> in = noiseSrc ? noise(1.0, (float)a) : sine(f, 1.0, (float)a);
            run(e, s, in, 128); return std::make_pair((double)e.pitchCv, (double)e.bright);
        };
        ch::Settings s = init(); s.centerNote = 52; s.pitchMode = ch::kNote; s.pitch = 64;
        const double on = cvAt(s, noteHz(52)).first, off = cvAt(s, noteHz(57)).first;
        s.pitch = 100; const double above = cvAt(s, noteHz(60)).first, below = cvAt(s, noteHz(46)).first;
        s.pitch = 127; const double everyAbove = cvAt(s, noteHz(70)).first;
        s.pitch = 30; const double belowZone = cvAt(s, noteHz(46)).first, aboveZone = cvAt(s, noteHz(60)).first;
        std::printf("MEASURE NOTE mode CV: single note on %.2f off %.2f; gradual above: +8 st %.2f, -6 st %.2f; all above +18 st %.2f; zone below: -6 st %.2f, +8 st %.2f\n", on, off, above, below, everyAbove, belowZone, aboveZone);
        CHECK(on > 0.8 && off < 0.1 && above > 0.3 && below < 0.05 && everyAbove > 0.95 && belowZone > 0.2 && aboveZone < 0.05, "NOTE zones");
        s.pitchMode = ch::kVoct; s.pitch = 64;
        const double v0 = cvAt(s, noteHz(52)).first, v1 = cvAt(s, noteHz(64)).first, vm = cvAt(s, noteHz(40)).first;
        s.pitch = 127; const double v6 = cvAt(s, noteHz(58)).first;
        std::printf("MEASURE V/OCT CV (1 V/oct): centre %.3f, +1 oct %.3f (want 0.200), -1 oct %.3f; 6 V/oct +6 st: %.3f (want 0.600)\n", v0, v1, vm, v6);
        CHECK(std::fabs(v0) < 0.02 && std::fabs(v1 - 0.2) < 0.03 && std::fabs(vm + 0.2) < 0.03 && std::fabs(v6 - 0.6) < 0.06, "V/OCT");
        s.pitchMode = ch::kTone; s.pitch = 100; s.toneCal = 20;
        const auto dull = cvAt(s, 200.0), bright = cvAt(s, 0.0, 0.3, true), mid = cvAt(s, 2500.0);
        std::printf("MEASURE TONE: brightness 200 Hz %.2f, 2.5 kHz %.2f, noise %.2f; CV (brighter = positive) %.2f / %.2f / %.2f\n", dull.second, mid.second, bright.second, dull.first, mid.first, bright.first);
        CHECK(dull.second < mid.second && mid.second < bright.second + 0.05 && bright.first > dull.first + 0.2, "TONE tracker");
        s.pitch = 20; const auto darkCv = cvAt(s, 200.0);
        CHECK(darkCv.first > 0.1, "TONE with the knob counter-clockwise reacts to darker input (%.2f)", darkCv.first);
        // RAMP slows the CV
        ch::Settings sr = init(); sr.pitchMode = ch::kVoct; sr.ramp = 100; sr.centerNote = 40;
        ch::Engine e; double t90 = -1; const double want = 0.2 * (52 - 40) / 12.0 * 5.0 / 5.0;
        run(e, sr, sine(noteHz(52), 3.0, 0.3f), 128, [&](size_t p) { if (t90 < 0 && e.pitchCv > want * 0.9 * 0.9) t90 = (double)p / FS; });
        std::printf("MEASURE RAMP 100: V/OCT CV reaches 80 %% after %.2f s (ramp %.2f s)\n", t90, ch::rampSec(100));
        CHECK(t90 > 0.3, "ramp");
    }

    // ---- patched DYN -> DEPTH ducking ---------------------------------------------------------------------------------------------
    {
        auto p2p = [&](double amp, bool autoOn)
        {
            ch::Engine e; ch::Settings s = init(); s.autoOn = autoOn; s.rate = 60; s.algo = ch::kChorus;
            double lo = 1e9, hi = -1e9;
            run(e, s, sine(330.0, 4.0, (float)amp), 16, [&](size_t p) { if (p > 96000) { lo = std::min(lo, (double)e.curDelayMs); hi = std::max(hi, (double)e.curDelayMs); } });
            return hi - lo;
        };
        const double quiet = p2p(0.01, true), loud = p2p(0.34, true), off = p2p(0.34, false);
        std::printf("MEASURE ducking: delay swing %.2f ms on a quiet note, %.2f ms on a loud one, %.2f ms with AUTO off (loud)\n", quiet, loud, off);
        CHECK(quiet > 6.0 && loud < quiet * 0.65 && off > 6.0, "ducking");
        // ALT and EXT modes
        ch::Engine e; ch::Settings s = init(); s.autoMode = ch::kAlt; s.depthAuto = 12; s.depth = 110; s.rate = 60;
        double lo = 1e9, hi = -1e9;
        run(e, s, sine(330.0, 3.0, 0.01f), 16, [&](size_t p) { if (p > 48000) { lo = std::min(lo, (double)e.curDelayMs); hi = std::max(hi, (double)e.curDelayMs); } });
        const double altQuiet = hi - lo; lo = 1e9; hi = -1e9;
        ch::Engine e2; run(e2, s, sine(330.0, 3.0, 0.34f), 16, [&](size_t p) { if (p > 48000) { lo = std::min(lo, (double)e2.curDelayMs); hi = std::max(hi, (double)e2.curDelayMs); } });
        std::printf("MEASURE ALT mode: swing %.2f ms quiet (alt value), %.2f ms loud (main knob)\n", altQuiet, hi - lo);
        CHECK(altQuiet < 3.0 && hi - lo > 10.0, "ALT mode");
        ch::Settings sx = init(); sx.autoMode = ch::kExt; sx.depthAuto = 20; sx.depth = 40; sx.extRate = 60; sx.dynamics = 40;
        auto swingExt = [&](double amp) { ch::Engine ex; double l = 1e9, h = -1e9; run(ex, sx, sine(330.0, 4.0, (float)amp), 16, [&](size_t p) { if (p > 96000) { l = std::min(l, (double)ex.curDelayMs); h = std::max(h, (double)ex.curDelayMs); } }); return h - l; };
        std::printf("MEASURE EXT mode: swing %.2f ms quiet, %.2f ms loud (DYN gates the internal LFO)\n", swingExt(0.01), swingExt(0.34));
    }

    // ---- sync, track tempo, calibration, centre pitch ----------------------------------------------------------------------------------
    {
        ch::Engine e; ch::Settings s = wetOnly(); s.rate = 40; s.sync = true; s.syncActive = true; s.bpm = 120.0; s.syncDiv = 2;
        std::vector<float> in(4096, 0.0f); run(e, s, in, 128);
        std::printf("MEASURE sync 1/4 at 120 BPM: RATE %.3f Hz (want 2.000)\n", e.curRateHz);
        CHECK(std::fabs(e.curRateHz - 2.0f) < 0.01f, "sync rate");
        s.syncDiv = 4; run(e, s, in, 128); CHECK(std::fabs(e.curRateHz - 8.0f) < 0.01f, "sync 1/16");
        s.syncDiv = 0; run(e, s, in, 128); CHECK(std::fabs(e.curRateHz - 0.5f) < 0.01f, "sync 1/1");
        s.syncActive = false; run(e, s, in, 128); CHECK(std::fabs(e.curRateHz - ch::rateHz(40)) < 0.01f, "free rate without a tempo");
    }
    {   // TRACK TEMPO: strums every 0.5 s -> 2 Hz
        ch::Engine e; ch::Settings s = init(); s.track = true; std::vector<float> in((size_t)(5.0 * FS), 0.0f);
        for (int k = 0; k < 9; ++k) for (size_t i = 0; i < (size_t)(0.12 * FS); ++i) in[(size_t)((0.3 + 0.5 * k) * FS) + i] = 0.34f * std::sin(2.0f * 3.14159265f * 220.0f * (float)i / FS);
        run(e, s, in, 128);
        const float hz = e.pub.trackHzVal.load(); const int seq = e.pub.trackSeq.load();
        std::printf("MEASURE TRACK TEMPO: strums at 0.5 s -> %.3f Hz (seq %d)\n", hz, seq);
        CHECK(seq > 0 && std::fabs(hz - 2.0f) < 0.1f, "track tempo");
    }
    {   // SET INPUT LVL and SET CENTER PITCH
        ch::Engine e; ch::Settings s = init(); s.cal = true; s.center = true;
        const auto in = sine(196.0, 1.0, 0.2f); std::vector<float> in2 = in; in2.resize((size_t)(1.6 * FS), 0.0f);
        ch::Settings held = s; ch::Settings freed = s; freed.cal = false; freed.center = false;
        std::vector<float> ol(128), orr(128);
        for (size_t p = 0; p + 128 <= in2.size(); p += 128) { e.set(p < (size_t)FS ? held : freed); e.process(&in2[p], &in2[p], ol.data(), orr.data(), 128); }
        const float db0 = e.pub.calDbVal.load(), cn = e.pub.capNote.load();
        std::printf("MEASURE SET INPUT LVL: peak %.1f dB (a 0.2 sine is %.1f dB); SET CENTER PITCH captured note %.2f (G3 = 55)\n", db0, db(0.2), cn);
        CHECK(e.pub.calSeq.load() == 1 && std::fabs(db0 - db(0.2)) < 2.0 && e.pub.centerSeq.load() == 1 && std::fabs(cn - 55.0f) < 0.5f, "calibration / centre capture");
    }

    // ---- Init level against bypass -------------------------------------------------------------------------------------------------
    {
        double worstDef = 0;
        for (const auto& sig : { saw(196, 6.0, 0.5f), noise(6.0, 0.3f), sine(330.0, 6.0, 0.4f) })
        {
            ch::Engine e; const auto o = run(e, init(), sig);
            const double d = db(rms(o.l, 24000, sig.size())) - db(rms(sig, 24000, sig.size()));
            worstDef = std::max(worstDef, std::fabs(d));
        }
        ch::Engine e; const auto in = saw(196, 6.0, 0.5f); const auto o = run(e, init(), in);
        const double d = db(rms(o.l, 0, in.size())) - db(rms(in, 0, in.size()));
        std::printf("MEASURE Init level against bypass on a plucked saw: %+.2f dB (worst of saw / noise / sine: %.2f dB)\n", d, worstDef);
        CHECK(std::fabs(d) < 2.0, "Init level %+.2f dB", d);
    }

    // ---- BENT: Bend off is bit-identical ---------------------------------------------------------------------------------------------
    {
        for (int algo = 0; algo < 3; ++algo)
        {
            ch::Settings a = init(), b = init(); a.algo = b.algo = algo; a.feedback = b.feedback = 80;
            b.bWander = 100; b.bRot = 100; b.bStarve = 100; b.bLeak = 100; b.bHum = 100; b.bShort = 100; b.bWord = 2; b.bend = false;
            ch::Engine e1, e2; const auto in = saw(220, 3.0);
            const auto o1 = run(e1, a, in), o2 = run(e2, b, in);
            bool same = true; for (size_t i = 0; i < in.size(); ++i) if (o1.l[i] != o2.l[i] || o1.r[i] != o2.r[i]) same = false;
            CHECK(same, "Bend off must be bit-identical to the stock engine (algo %d)", algo);
            b.bend = true; ch::Engine e3; const auto o3 = run(e3, b, in);
            bool diff = false; for (size_t i = 0; i < in.size(); ++i) if (o3.l[i] != o1.l[i]) diff = true;
            CHECK(diff && finite(o3.l, 3.0f) && finite(o3.r, 3.0f), "Bend on must change the sound and stay finite (algo %d)", algo);
        }
    }

    // ---- every program ----------------------------------------------------------------------------------------------------------------
    {
        int idx = 0;
        for (const ProgDef& pd : programs())
        {
            ch::Engine e; const ch::Settings s = progSettings(pd);
            const auto in = saw(196, 8.0, 0.5f);
            const auto o = run(e, s, in);
            const double r = rms(o.l, 0, in.size());
            float pk = 0; for (float x : o.l) pk = std::max(pk, std::fabs(x));
            const double d = db(r) - db(rms(in, 0, in.size()));
            std::printf("MEASURE program %2d %-30s level %+5.1f dB  peak %.2f\n", idx, pd.name, d, pk);
            CHECK(finite(o.l) && finite(o.r), "program %s not finite / over full scale", pd.name);
            CHECK(r > 1e-3, "program %s is silent", pd.name);
            ++idx;
        }
    }

    // ---- random-parameter stress ------------------------------------------------------------------------------------------------------
    for (int run_ = 0; run_ < 4; ++run_)
    {
        ch::Engine e; ch::Rng rng(1000 + (uint32_t)run_ * 77);
        const auto in = noise(25.0, 0.5f);
        bool ok = true; float pk = 0;
        std::vector<float> ol(128), orr(128);
        ch::Settings cur;
        const int ints[] = { kLevelMode, kDynMode, kInputLevel, kPitchMode, kShape, kAlgo, kAutoMode, kPatchLevel, kPatchRate, kPatchDepth, kPatchFb };
        for (size_t p = 0; p + 128 <= in.size(); p += 128)
        {
            if ((p / 128) % 96 == 0)
            {
                float v[kNumParams]; for (int i = 0; i < kNumParams; ++i) v[i] = kDef[i];
                for (int i : { kFxLevel, kLevelAuto, kDepth, kDepthAuto, kDynamics, kRate, kRateAuto, kFeedback, kFbAuto, kPitch, kRelease, kRamp, kExtRate, kWidth, kInputCal, kToneCal })
                    v[i] = rng.uni() * 127.0f;
                for (int i : ints) v[i] = (float)(int)(rng.uni() * 2.99f);
                v[kCenterNote] = 24.0f + rng.uni() * 72.0f;
                v[kAuto] = rng.uni() > 0.2f; v[kOn] = rng.uni() > 0.2f; v[kSync] = rng.uni() > 0.5f; v[kSyncDiv] = (float)(int)(rng.uni() * 4.99f);
                v[kCal] = rng.uni() > 0.8f; v[kCenter] = rng.uni() > 0.8f; v[kTrack] = rng.uni() > 0.8f;
                v[kBend] = run_ >= 2;
                for (int i : { kBWander, kBRot, kBStarve, kBLeak, kBHum, kBShort }) v[i] = rng.uni() * 127.0f;
                v[kBWord] = (float)(int)(rng.uni() * 2.99f);
                v[kLevel] = 64.0f;
                cur = toSettings(v);
                cur.syncActive = rng.uni() > 0.5f; cur.bpm = 60.0 + 120.0 * (double)rng.uni();
            }
            e.set(cur);
            e.process(&in[p], &in[p], ol.data(), orr.data(), 128);
            for (int i = 0; i < 128; ++i) { if (!std::isfinite(ol[(size_t)i]) || !std::isfinite(orr[(size_t)i])) ok = false; pk = std::max(pk, std::max(std::fabs(ol[(size_t)i]), std::fabs(orr[(size_t)i]))); }
        }
        std::printf("MEASURE stress %d (bend %s): peak %.2f\n", run_, run_ >= 2 ? "on" : "off", pk);
        CHECK(ok && pk < 6.0f, "stress run %d unstable (peak %.2f)", run_, pk);
    }
    // odd block sizes
    {
        ch::Engine e; const auto in = noise(3.0, 0.4f); std::vector<float> ol(512), orr(512); size_t p = 0; int k = 0; bool ok = true;
        const int sizes[] = { 32, 33, 64, 100, 127, 128, 255, 512, 17, 1 };
        while (p + 512 <= in.size()) { const int n = sizes[k++ % 10]; e.set(init()); e.process(&in[p], &in[p], ol.data(), orr.data(), n); for (int i = 0; i < n; ++i) if (!std::isfinite(ol[(size_t)i])) ok = false; p += (size_t)n; }
        CHECK(ok, "odd block sizes");
    }

    // ---- CPU ----------------------------------------------------------------------------------------------------------------------------
    {
        ch::Engine e; ch::Settings s = init(); s.algo = ch::kEnsemble; s.feedback = 90; s.autoMode = ch::kSum; s.patch[0] = 1; s.patch[1] = 2; s.patch[3] = 1;
        const auto in = noise(10.0, 0.3f);
        const auto t0 = std::chrono::steady_clock::now();
        const auto o = run(e, s, in, 128);
        const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        std::printf("MEASURE CPU, ensemble + both trackers + four patches: %.2f %% of one PC core\n", 100.0 * sec / 10.0);
        CHECK(finite(o.l, 4.0f), "cpu run");
    }
    {
        ch::Engine e; const auto in = noise(10.0, 0.3f);
        const auto t0 = std::chrono::steady_clock::now();
        const auto o = run(e, init(), in, 128);
        const double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        std::printf("MEASURE CPU, Init: %.2f %% of one PC core\n", 100.0 * sec / 10.0);
        CHECK(finite(o.l), "cpu run init");
    }
    std::printf(fails ? "\n%d FAILED\n" : "\nall tests passed\n", fails);
    return fails ? 1 : 0;
}
