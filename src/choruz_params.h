// choruz_params.h - Choruz parameter list and its map onto the AUTO Chorus's MIDI CCs.
//
// SPDX-License-Identifier: MIT
//
// PARAMETER ORDER IS FROZEN (saved projects, the skin, the Knob FX mapping and Q-Links depend on it). Only append.
// Knobs carry the maker's CC value 0..127; the three-way switches are choices 0 / 1 / 2 (CC thirds 0-42 / 43-84 /
// 85-127). docs/CC-MAP.md prints the table.
#pragma once

namespace chp {

enum P
{
    kLevel,                                                        // ours: master level (parameter 0 is nudged by the host on load)
    // --- the face: left tower top to bottom -----------------------------------------------------------------------
    kLevelMode, kFxLevel, kLevelAuto, kDepth, kDepthAuto,          // IN / WET / MIX, LEVEL, its mini knob, DEPTH, its mini knob
    kDynamics, kDynMode, kAuto,                                    // DYNAMICS (threshold), FAST / RISE / GATE, AUTO footswitch
    // --- right tower top to bottom --------------------------------------------------------------------------------
    kInputLevel, kRate, kRateAuto, kFeedback, kFbAuto,             // INST / LINE / EU, RATE, mini, FEEDBACK, mini
    kPitch, kPitchMode, kOn,                                       // PITCH, NOTE / TONE / V/OCT, ON footswitch
    // --- the centre channel ---------------------------------------------------------------------------------------
    kShape, kAlgo, kAutoMode,                                      // SAW / SINE / RAMP, CHORUS / ENSEMBLE / FLANGE, SUM / EXT / ALT
    kPatchLevel, kPatchRate, kPatchDepth, kPatchFb,                // the patch bay: none / DYN / PITCH into each CV input (ours)
    // --- the hidden layer (hold AUTO / ON on the pedal) and ours --------------------------------------------------
    kRelease, kRamp, kCenterNote, kCal, kCenter, kTrack, kExtRate, // RELEASE, RAMP, centre pitch, the three "hold + play" keys, EXT LFO rate
    kSync, kSyncDiv, kWidth, kLive, kInputCal, kToneCal,           // Sync MPC, division, Width, Live Screen, stored calibration
    // --- read-only status (the live LED bars; written by the screen thread, never automatable) ---------------------
    kStDynIn, kStDynCv, kStPitCur, kStPitCv, kStCv1, kStCv2, kStCv3, kStCv4,
    // --- BENT page (appended): circuit bends on the codec / DSP board, all inert while Bend is down --------------------
    kBWander, kBRot, kBStarve, kBLeak, kBHum, kBShort, kBWord, kBend,
    kNumParams
};

// CC number per parameter (-1 = plugin only, no pedal CC).
constexpr int kCC[kNumParams] = {
    -1,
    25, 8, 16, 10, 18,
    13, 20, 28,
    26, 9, 17, 11, 19,
    14, 21, 27,
    23, 22, 24,
    -1, -1, -1, -1,
    12, 15, -1, -1, -1, -1, -1,
    -1, -1, -1, -1, -1, -1,
    -1, -1, -1, -1, -1, -1, -1, -1,
    -1, -1, -1, -1, -1, -1, -1, -1,
};

}  // namespace chp
