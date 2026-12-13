// Choruz.cpp - Choruz: a chorus / ensemble / flanger whose depth, rate, feedback and level follow how you play, through a
// patch bay of dynamics and pitch trackers, an insert effect for standalone MPCs, modelled on the Gamechanger Audio
// AUTO Chorus. Every knob holds the pedal's own MIDI CC value.
//
// SPDX-License-Identifier: MIT
//
// The DSP lives in src/choruz_engine.h, the parameter list and CC map in src/choruz_params.h, the defaults / settings map /
// factory programs in src/choruz_map.h (all shared with the tests). This file turns the parameters (and the MPC tempo)
// into engine Settings, runs the engine and formats the values.
//
// Threads. The audio path is built the MoodRing 0.1.3 way: process() never calls the host (except to report the
// knobs after a preset pick, gc_preset_report.h) and writes no parameter;
// prepare()/reset() can arrive on the UI thread while process() runs (host contract), so they only raise a flag and the
// engine is reset at the start of the next block, on the audio thread.
// ONE deliberate exception, the same one Loopsy ships: a small "screen" worker (about 16 ticks a second, started 1.5 s
// after the plugin is made, never touching the audio thread's data except through atomics) copies the trackers' state to
// the read-only status parameters that draw the live LED bars, and writes the three values the pedal learns while you
// hold a footswitch and play (CAL = the input-level calibration, CENTER = the centre pitch, TRACK = the strumming tempo
// into RATE). The LIVE SCREEN parameter switches the bar updates off (the learned values still arrive). It is unverified
// on hardware: see docs/DESIGN.md.
//
// MIDI: the MPC gives effects no MIDI and drops plugin MIDI output, so there is no MIDI code. The parameter values are
// the pedal's CC values; docs/CC-MAP.md shows how to drive the real pedal from an MPC MIDI track.

#include "mpc_plugin.h"
#include "gc_preset_report.h"   // the MPC's knobs follow a preset pick
#include "choruz_engine.h"
#include "choruz_map.h"
#include "choruz_params.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cmath>
#include <cstdio>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

using namespace chp;

class Choruz : public mpc::Plugin
{
public:
    Choruz() : mpc::Plugin(makeInfo())
    {
        using namespace mpc;
        auto knob = [&](const char* id, const char* name, int idx) { addParam(floatParam(id, name, 0.0f, 127.0f, kDef[idx], "", 0)); };
        auto sw = [&](const char* id, const char* name, int idx) { addParam(boolParam(id, name, kDef[idx] >= 0.5f)); };
        auto pick = [&](const char* id, const char* name, std::vector<std::string> c, int idx) { addParam(choiceParam(id, name, std::move(c), (int)kDef[idx])); };
        auto ro = [&](Param p) { p.automatable = false; addParam(p); };
        knob("level", "Level", kLevel);
        // the face, left tower
        pick("levelmode", "Level Mode", { "In", "Wet", "Mix" }, kLevelMode);
        knob("fxlevel", "Fx Level", kFxLevel);
        knob("levelauto", "Level Auto", kLevelAuto);
        knob("depth", "Depth", kDepth);
        knob("depthauto", "Depth Auto", kDepthAuto);
        knob("dynamics", "Dynamics", kDynamics);
        pick("dynmode", "Dyn Mode", { "Fast", "Rise", "Gate" }, kDynMode);
        sw("auto", "Auto", kAuto);
        // right tower
        pick("inputlevel", "Input Level", { "Inst", "Line", "EU" }, kInputLevel);
        knob("rate", "Rate", kRate);
        knob("rateauto", "Rate Auto", kRateAuto);
        knob("feedback", "Feedback", kFeedback);
        knob("fbauto", "Fb Auto", kFbAuto);
        knob("pitch", "Pitch", kPitch);
        pick("pitchmode", "Pitch Mode", { "Note", "Tone", "V/Oct" }, kPitchMode);
        sw("on", "On", kOn);
        // the centre channel
        pick("shape", "Shape", { "Saw", "Sine", "Ramp" }, kShape);
        pick("algo", "Algorithm", { "Chorus", "Ensemble", "Flange" }, kAlgo);
        pick("automode", "Auto Mode", { "Sum", "Ext", "Alt" }, kAutoMode);
        pick("patch_level", "Patch Level", { "None", "Dyn", "Pitch" }, kPatchLevel);
        pick("patch_rate", "Patch Rate", { "None", "Dyn", "Pitch" }, kPatchRate);
        pick("patch_depth", "Patch Depth", { "None", "Dyn", "Pitch" }, kPatchDepth);
        pick("patch_fb", "Patch Fback", { "None", "Dyn", "Pitch" }, kPatchFb);
        // the hidden layer, and ours
        knob("release", "Release", kRelease);
        knob("ramp", "Ramp", kRamp);
        addParam(floatParam("centernote", "Center Note", 24.0f, 96.0f, kDef[kCenterNote], "", 0));
        sw("cal", "Set Input Lvl", kCal);
        sw("center", "Set Center", kCenter);
        sw("track", "Track Tempo", kTrack);
        knob("extrate", "Ext LFO Rate", kExtRate);
        sw("sync", "Sync MPC", kSync);
        pick("syncdiv", "Sync Div", { "1/1", "1/2", "1/4", "1/8", "1/16" }, kSyncDiv);
        knob("width", "Width", kWidth);
        sw("live", "Live Screen", kLive);
        knob("inputcal", "Input Cal", kInputCal);
        knob("tonecal", "Tone Cal", kToneCal);
        // read-only screen values (the live LED bars)
        ro(intParam("st_dynin", "Dyn Input", 0, 11, 0));
        ro(intParam("st_dyncv", "Dyn CV", 0, 11, 0));
        ro(intParam("st_pitcur", "Pitch Cursor", 0, 11, 11));
        ro(intParam("st_pitcv", "Pitch CV", 0, 10, 5));
        ro(intParam("st_cv1", "CV In Level", 0, 4, 2));
        ro(intParam("st_cv2", "CV In Rate", 0, 4, 2));
        ro(intParam("st_cv3", "CV In Depth", 0, 4, 2));
        ro(intParam("st_cv4", "CV In Fback", 0, 4, 2));
        // BENT page: circuit bends on the codec / DSP board. Plugin-only (no pedal CC); inert while Bend is down.
        knob("b_wander", "Wander", kBWander);      // finger on the clock crystal: the delay time wanders
        knob("b_rot", "Bit Rot", kBRot);           // stray bits on a RAM data line: runs of stored samples flip sign
        knob("b_starve", "Starve", kBStarve);      // starved supply: the loop loses bits and gain
        knob("b_leak", "Leak", kBLeak);            // output bodged back to the input
        knob("b_hum", "Hum", kBHum);               // body contact: mains hum
        knob("b_short", "Short", kBShort);         // two CV jacks shorted: the DYN CV leaks into every parameter
        pick("b_word", "Word", { "Float", "12 bit", "8 bit" }, kBWord);   // word size of the delay RAM
        sw("b_bend", "Bend", kBend);               // the master toggle: down = stock
        if (numParams() != kNumParams) mpc::log("Choruz: parameter count mismatch");
        addPrograms();
        start_ = std::chrono::steady_clock::now();
        worker_ = std::thread([this] { screenLoop(); });
    }

    ~Choruz() override
    {
        { std::lock_guard<std::mutex> lk(wm_); quit_ = true; }
        wcv_.notify_all();
        if (worker_.joinable()) worker_.join();
    }

    void prepare(double sampleRate, int /*maxBlockSize*/) override
    {
        pendingFs_.store(sampleRate > 1000.0 ? sampleRate : 48000.0, std::memory_order_release);
        resetPending_.store(true, std::memory_order_release);
    }

    void reset() override { resetPending_.store(true, std::memory_order_release); }

    void process(mpc::ProcessContext& ctx) override
    {
        const double newFs = pendingFs_.exchange(0.0, std::memory_order_acq_rel);
        if (newFs > 0.0) { fs_ = newFs; engine_.prepare((float)fs_); resetPending_.store(true); }
        if (resetPending_.exchange(false, std::memory_order_acq_rel)) engine_.reset();

        const int n = ctx.numFrames;
        float v[kNumParams];
        for (int i = 0; i < kNumParams; ++i) v[i] = param(i).toPlain(getNormalised(i));
        ch::Settings s = toSettings(v);
        s.syncActive = ctx.transport.playing && ctx.transport.tempoValid;
        s.bpm = std::clamp(ctx.transport.bpm, 20.0, 400.0);
        engine_.set(s);
        const float* inL = ctx.inputs[0];
        const float* inR = ctx.numInputs > 1 ? ctx.inputs[1] : ctx.inputs[0];
        float* outL = ctx.outputs[0];
        float* outR = ctx.numOutputs > 1 ? ctx.outputs[1] : ctx.outputs[0];
        engine_.process(inL, inR, outL, outR, n);
    }

    bool formatValue(int index, float v, std::string& out) override
    {
        char buf[40];
        const int iv = (int)std::lround(v);
        auto pct = [&](float x) { std::snprintf(buf, sizeof buf, "%d %%", (int)std::lround(x * 100.0f)); out = buf; return true; };
        switch (index)
        {
            case kLevel:
            {
                const float g = ch::levelGain(v);
                if (g <= 0.0f) { out = "Off"; return true; }
                std::snprintf(buf, sizeof buf, "%+.1f dB", 20.0 * std::log10((double)g)); out = buf; return true;
            }
            case kFxLevel: case kDepth: case kFeedback: case kWidth: case kToneCal: case kDynamics:
                return pct(v / 127.0f);
            case kLevelAuto: case kDepthAuto: case kRateAuto: case kFbAuto:
            {
                const float a = ch::attOf(v);
                if (a == 0.0f) { out = "0"; return true; }
                std::snprintf(buf, sizeof buf, "%+d %%", (int)std::lround(a * 100.0f)); out = buf; return true;
            }
            case kRate:
            {
                const float hz = ch::rateHz(v);
                if (hz <= 0.0f) out = "0 Hz";
                else { std::snprintf(buf, sizeof buf, hz < 10.0f ? "%.2f Hz" : (hz < 100.0f ? "%.1f Hz" : "%.0f Hz"), (double)hz); out = buf; }
                return true;
            }
            case kRelease:
                if (std::fabs(v - 64.0f) < 2.5f) out = "Follows";
                else if (v < 64.0f) { std::snprintf(buf, sizeof buf, "Fast %d", (int)std::lround((64.0f - v) / 64.0f * 100.0f)); out = buf; }
                else if (v >= 126.0f) out = "Holds";
                else { std::snprintf(buf, sizeof buf, "Hold %.1f s", (double)ch::releaseHoldSec(v)); out = buf; }
                return true;
            case kRamp:
            {
                const float s = ch::rampSec(v);
                if (s <= 0.0f) out = "Off"; else { std::snprintf(buf, sizeof buf, "%d ms", (int)std::lround(s * 1000.0f)); out = buf; }
                return true;
            }
            case kPitch:
                switch ((int)std::lround(get(kPitchMode)))
                {
                    case ch::kVoct: std::snprintf(buf, sizeof buf, "%.1f V/oct", (double)ch::voltsPerOct(v)); out = buf; return true;
                    case ch::kTone: out = v < 62.0f ? "Darker" : (v > 66.0f ? "Brighter" : "Centre"); return true;
                    default: out = v < 62.0f ? "Below" : (v > 66.0f ? "Above" : "Note"); return true;
                }
            case kCenterNote:
            {
                static const char* nm[12] = { "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B" };
                const int n = (int)std::lround(v);
                std::snprintf(buf, sizeof buf, "%s%d", nm[((n % 12) + 12) % 12], n / 12 - 1); out = buf; return true;
            }
            case kExtRate:
                std::snprintf(buf, sizeof buf, "%.2f Hz", (double)ch::extLfoHz(v)); out = buf; return true;
            case kInputCal:
                std::snprintf(buf, sizeof buf, "%.0f dB", (double)ch::calDb(v)); out = buf; return true;
            case kStDynIn: case kStDynCv: case kStPitCur: case kStPitCv: case kStCv1: case kStCv2: case kStCv3: case kStCv4:
                out = ""; return true;
            case kBWander: case kBRot: case kBStarve: case kBLeak: case kBHum: case kBShort:
                if (iv <= 0) { out = "Off"; return true; }
                return pct(v / 127.0f);
            default: break;
        }
        if (index < kNumParams && param(index).kind == mpc::Param::Kind::Float)
        {
            std::snprintf(buf, sizeof buf, "%d", iv);
            out = buf; return true;
        }
        return false;
    }

private:
    static mpc::PluginInfo makeInfo()
    {
        mpc::PluginInfo i;
        i.name = "Choruz";
        i.vendor = "GreasyCratez";
        i.uniqueId = MPC_FOURCC('C', 'h', 'r', 'z');   // == "uid" in plugin.json
        i.version = 2020;
        i.isInstrument = false;
        i.numInputs = 2;
        i.numOutputs = 2;
        i.sendsMidi = false;
        i.wantsMidi = false;
        i.tailSamples = 0;
        return i;
    }

    void addPrograms()
    {
        for (const ProgDef& pd : programs())
        {
            std::vector<float> v((size_t)numParams());
            for (int i = 0; i < numParams(); ++i) v[(size_t)i] = param(i).def;
            for (const KV& x : pd.kv) v[(size_t)x.p] = x.v;
            addProgram(pd.name, v);
        }
    }

    // ---- the screen worker ---------------------------------------------------------------------------------------
    void screenLoop()
    {
        std::unique_lock<std::mutex> lk(wm_);
        while (!quit_)
        {
            wcv_.wait_for(lk, std::chrono::milliseconds(62));
            if (quit_) break;
            lk.unlock();
            screenTick();
            lk.lock();
        }
    }

    // Writes a value from the worker. With Live Screen off this NEVER calls the host (set() only: the value is stored and the sound
    // follows, the screen redraws when the host next asks). With it on, host notifications are budgeted: only changed values and
    // at most kBudget per second in total.
    static constexpr int kBudget = 200;
    void push(int p, float plain, bool force = false)
    {
        if (!force && std::fabs(get(p) - plain) < 1e-4f) return;
        set(p, plain);
        if (!getBool(kLive)) return;
        const auto now = std::chrono::steady_clock::now();
        if (now - budgetT0_ >= std::chrono::seconds(1)) { budgetT0_ = now; budgetN_ = 0; }
        if (budgetN_ >= kBudget) return;
        ++budgetN_;
        notifyHostParameterChanged(p);
    }

    void screenTick()
    {
        if (std::chrono::steady_clock::now() - start_ < std::chrono::milliseconds(1500)) return;
        const ch::Pub& pb = engine_.pub;
        // the three things the pedal learns while a footswitch is held (they arrive when the key is released)
        const int cs = pb.calSeq.load(std::memory_order_acquire);
        if (cs != lastCal_)
        {
            lastCal_ = cs;
            const float db = pb.calDbVal.load(std::memory_order_relaxed);
            push(kInputCal, std::min(127.0f, std::max(0.0f, (db + 40.0f) / 40.0f * 127.0f)));
            push(kToneCal, std::min(127.0f, std::max(0.0f, pb.calTone.load(std::memory_order_relaxed) * 127.0f)));
        }
        const int ce = pb.centerSeq.load(std::memory_order_acquire);
        if (ce != lastCenter_)
        {
            lastCenter_ = ce;
            push(kCenterNote, std::min(96.0f, std::max(24.0f, std::round(pb.capNote.load(std::memory_order_relaxed)))));
        }
        const int ts = pb.trackSeq.load(std::memory_order_acquire);
        if (ts != lastTrack_)
        {
            lastTrack_ = ts;
            if (getBool(kTrack))
            {
                const float k = std::round(ch::rateKnobOf(pb.trackHzVal.load(std::memory_order_relaxed)));
                if (std::fabs(get(kRate) - k) >= 1.0f) push(kRate, k);
            }
        }
        if (!getBool(kLive))
        {
            if (liveWas_) { liveWas_ = false; for (int i = 0; i < 8; ++i) set(kStDynIn + i, param(kStDynIn + i).def); }   // the bars rest; no host call
            return;
        }
        liveWas_ = true;
        ++tick_;
        auto seg = [](float x, int hi) { return std::min(hi, std::max(0, (int)std::lround(x))); };
        push(kStDynIn, (float)seg(pb.dynPos.load(std::memory_order_relaxed) * 11.0f, 11));
        push(kStDynCv, (float)seg(pb.dynCv.load(std::memory_order_relaxed) * 11.0f, 11));
        const float cur = pb.pitCursor.load(std::memory_order_relaxed);
        int c = cur < 0.0f ? 11 : seg(cur, 10);
        if (cur >= 0.0f && cur - std::floor(cur) >= 0.2f && (tick_ & 2)) c = 11;      // off the bar: the cursor blinks at its edge
        push(kStPitCur, (float)c);
        push(kStPitCv, (float)seg(pb.pitCv.load(std::memory_order_relaxed) * 5.0f + 5.0f, 10));
        for (int i = 0; i < 4; ++i) push(kStCv1 + i, (float)seg(pb.cvIn[i].load(std::memory_order_relaxed) * 2.0f + 2.0f, 4));
    }

    ch::Engine engine_;
    double fs_ = 48000.0;
    std::atomic<double> pendingFs_{ 0.0 };
    std::atomic<bool> resetPending_{ true };
    // screen worker
    std::chrono::steady_clock::time_point start_;
    std::thread worker_;
    std::mutex wm_;
    std::condition_variable wcv_;
    bool quit_ = false;
    int lastCal_ = 0, lastCenter_ = 0, lastTrack_ = 0, tick_ = 0, budgetN_ = 0;
    bool liveWas_ = false;
    std::chrono::steady_clock::time_point budgetT0_ = std::chrono::steady_clock::now();
};

GC_PLUGIN_ENTRY(Choruz)
