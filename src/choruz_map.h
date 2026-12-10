// choruz_map.h - parameter defaults, plain values -> engine Settings and the factory programs.
//
// SPDX-License-Identifier: MIT
//
// Shared by the plugin and tests/dsp_test.cpp, so the tests render exactly the programs the user gets.
#pragma once

#include "choruz_engine.h"
#include "choruz_params.h"

#include <cmath>
#include <initializer_list>

namespace chp {

// Plain defaults, in parameter order (knobs 0..127, choices = index, switches 0/1). Init = a classic chorus whose depth
// the DYNAMICS tracker ducks on loud notes (patch DYN -> DEPTH), so the six Knob FX knobs already show the AUTO idea.
constexpr float kDef[kNumParams] = {
    64,                                  // Level
    2, 64, 64, 90, 40, 64, 0, 1,         // Level mode MIX, LEVEL 50 %, mini, DEPTH, mini (ducks a little), DYNAMICS, FAST, AUTO on
    0, 60, 64, 10, 64, 64, 0, 1,         // INST, RATE (1.7 Hz), mini, FEEDBACK 8 %, mini, PITCH, NOTE, ON
    1, 0, 0,                             // SINE, CHORUS, SUM
    0, 0, 1, 0,                          // patch: LEVEL none, RATE none, DEPTH <- DYN, FBACK none
    64, 0, 52, 0, 0, 0, 40,              // RELEASE (follows), RAMP 0, centre E3, Cal, Center, Track, EXT LFO rate
    0, 2, 32, 0, 96, 40,                 // Sync MPC off, 1/4, Width, Live Screen OFF (background-thread host notification: experimental), input cal, tone cal
    0, 0, 11, 5, 2, 2, 2, 2,             // status
    0, 0, 0, 0, 0, 0, 0, 0,              // BENT
};

inline ch::Settings toSettings(const float* v)
{
    auto i = [&](int k) { return (int)std::lround(v[k]); };
    auto c3 = [&](int k) { return std::min(2, std::max(0, i(k))); };
    ch::Settings s;
    s.level = v[kLevel]; s.levelMode = c3(kLevelMode); s.fxLevel = v[kFxLevel]; s.levelAuto = v[kLevelAuto];
    s.depth = v[kDepth]; s.depthAuto = v[kDepthAuto]; s.dynamics = v[kDynamics]; s.dynMode = c3(kDynMode);
    s.autoOn = v[kAuto] >= 0.5f; s.inputLevel = c3(kInputLevel); s.rate = v[kRate]; s.rateAuto = v[kRateAuto];
    s.feedback = v[kFeedback]; s.fbAuto = v[kFbAuto]; s.pitch = v[kPitch]; s.pitchMode = c3(kPitchMode); s.on = v[kOn] >= 0.5f;
    s.shape = c3(kShape); s.algo = c3(kAlgo); s.autoMode = c3(kAutoMode);
    s.patch[0] = c3(kPatchLevel); s.patch[1] = c3(kPatchRate); s.patch[2] = c3(kPatchDepth); s.patch[3] = c3(kPatchFb);
    s.release = v[kRelease]; s.ramp = v[kRamp]; s.centerNote = v[kCenterNote];
    s.cal = v[kCal] >= 0.5f; s.center = v[kCenter] >= 0.5f; s.track = v[kTrack] >= 0.5f;
    s.extRate = v[kExtRate]; s.sync = v[kSync] >= 0.5f; s.syncDiv = std::min(4, std::max(0, i(kSyncDiv)));
    s.width = v[kWidth]; s.inputCal = v[kInputCal]; s.toneCal = v[kToneCal];
    s.bend = v[kBend] >= 0.5f;
    s.bWander = v[kBWander]; s.bRot = v[kBRot]; s.bStarve = v[kBStarve]; s.bLeak = v[kBLeak]; s.bHum = v[kBHum]; s.bShort = v[kBShort];
    s.bWord = std::min(2, std::max(0, i(kBWord)));
    return s;
}

struct KV { int p; float v; };
struct ProgDef { const char* name; std::initializer_list<KV> kv; };

inline const std::initializer_list<ProgDef>& programs()
{
    // algo: 0 chorus, 1 ensemble, 2 flange; dyn mode 0 fast, 1 rise, 2 gate; pitch mode 0 note, 1 tone, 2 v/oct;
    // patch: 0 none, 1 DYN, 2 PITCH; automation mode 0 sum, 1 ext, 2 alt. Attenuverters: 64 = 0, 0 = -1, 127 = +1.
    static const std::initializer_list<ProgDef> p = {
        { "Init", {} },
        { "Ducking Ensemble", { { kAlgo, 1 }, { kDepth, 96 }, { kRate, 44 }, { kDepthAuto, 8 }, { kDynamics, 40 }, { kRelease, 74 }, { kFxLevel, 70 }, { kLevel, 60 } } },
        { "Rising Rate", { { kDynMode, 1 }, { kPatchDepth, 0 }, { kPatchRate, 1 }, { kRate, 36 }, { kRateAuto, 104 }, { kDepth, 84 }, { kDynamics, 26 }, { kRelease, 70 }, { kFxLevel, 74 } } },
        { "Talking Flange", { { kAlgo, 2 }, { kDynMode, 2 }, { kPatchDepth, 0 }, { kPatchRate, 1 }, { kRate, 30 }, { kRateAuto, 112 }, { kDepth, 100 }, { kFeedback, 88 }, { kDynamics, 46 }, { kRelease, 52 }, { kFxLevel, 80 }, { kLevel, 56 } } },
        { "Ring Follow", { { kAlgo, 0 }, { kPatchDepth, 0 }, { kPatchRate, 2 }, { kPitchMode, 2 }, { kPitch, 72 }, { kRate, 104 }, { kRateAuto, 84 }, { kDepth, 34 }, { kFxLevel, 56 }, { kCenterNote, 52 }, { kLevel, 50 } } },
        { "Animated Vibrato", { { kFxLevel, 127 }, { kFeedback, 0 }, { kDepth, 44 }, { kRate, 52 }, { kPatchDepth, 1 }, { kDepthAuto, 110 }, { kPatchRate, 1 }, { kRateAuto, 96 }, { kDynamics, 20 }, { kDynMode, 1 }, { kRelease, 78 } } },
        { "Targeted Mod", { { kAlgo, 1 }, { kPatchDepth, 2 }, { kDepth, 8 }, { kDepthAuto, 120 }, { kPitch, 40 }, { kDepth, 8 }, { kRate, 62 }, { kRamp, 30 }, { kFxLevel, 80 }, { kCenterNote, 52 } } },
        { "Static Comb", { { kAlgo, 2 }, { kRate, 0 }, { kDepth, 72 }, { kFeedback, 70 }, { kPatchDepth, 0 }, { kFxLevel, 64 }, { kLevel, 56 } } },
        { "Jet Flange", { { kAlgo, 2 }, { kRate, 22 }, { kDepth, 120 }, { kFeedback, 98 }, { kPatchDepth, 0 }, { kFxLevel, 64 }, { kLevel, 56 } } },
        { "Wide Ensemble", { { kAlgo, 1 }, { kWidth, 127 }, { kDepth, 72 }, { kRate, 34 }, { kPatchDepth, 0 }, { kFxLevel, 80 }, { kLevel, 60 } } },
        { "V/Oct Sweep", { { kAlgo, 2 }, { kPitchMode, 2 }, { kPitch, 60 }, { kPatchDepth, 0 }, { kPatchFb, 2 }, { kFbAuto, 104 }, { kFeedback, 52 }, { kRate, 28 }, { kDepth, 76 }, { kRamp, 40 }, { kFxLevel, 70 } } },
        { "Gate Chop", { { kDynMode, 2 }, { kPatchDepth, 0 }, { kPatchLevel, 1 }, { kLevelAuto, 124 }, { kFxLevel, 24 }, { kDepth, 90 }, { kRate, 56 }, { kDynamics, 50 }, { kRelease, 44 } } },
        { "Alt Invert", { { kAutoMode, 2 }, { kPatchDepth, 1 }, { kDepthAuto, 12 }, { kDepth, 110 }, { kRate, 46 }, { kDynamics, 34 }, { kRelease, 72 }, { kFxLevel, 74 } } },
        { "Ext Duck", { { kAutoMode, 1 }, { kPatchDepth, 1 }, { kDepthAuto, 12 }, { kDepth, 40 }, { kRate, 52 }, { kExtRate, 52 }, { kDynamics, 40 }, { kRelease, 70 }, { kFxLevel, 76 } } },
        { "Tape Wobble", { { kShape, 0 }, { kDepth, 36 }, { kRate, 28 }, { kPatchDepth, 0 }, { kFxLevel, 100 }, { kFeedback, 0 }, { kLevel, 62 } } },
        { "Synced Shimmer", { { kAlgo, 1 }, { kSync, 1 }, { kSyncDiv, 3 }, { kDepth, 70 }, { kPatchDepth, 0 }, { kFxLevel, 76 }, { kWidth, 90 } } },
        { "Bent: Finger On The Crystal", { { kBend, 1 }, { kBWander, 100 }, { kDepth, 60 }, { kRate, 40 }, { kFxLevel, 80 } } },
        { "Bent: Bit Rot", { { kBend, 1 }, { kBRot, 90 }, { kBWord, 2 }, { kAlgo, 1 }, { kDepth, 70 }, { kFxLevel, 80 } } },
        { "Bent: Starved Feedback", { { kBend, 1 }, { kBStarve, 100 }, { kAlgo, 2 }, { kFeedback, 90 }, { kRate, 26 }, { kDepth, 90 }, { kPatchDepth, 0 }, { kFxLevel, 70 } } },
        { "Bent: Shorted Jacks", { { kBend, 1 }, { kBShort, 110 }, { kBHum, 40 }, { kPatchRate, 1 }, { kRateAuto, 90 }, { kPatchFb, 1 }, { kFbAuto, 90 }, { kDepth, 70 }, { kFxLevel, 60 }, { kLevel, 52 } } },
    };
    return p;
}

}  // namespace chp
