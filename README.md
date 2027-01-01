# Choruz

![Choruz](docs/screenshots/choruz.png)

A chorus, ensemble and flanger that listens to you, for Akai MPC standalone, by GreasyCratez.
A dynamics tracker and a pitch tracker (a cable "patch bay") steer the level, rate, depth and feedback of the modulation, so the chorus
moves with how and what you play. An effect: it also runs on the MPC Sample as Knob FX. Original code, a recreation in spirit of a
well-known auto-modulation pedal; no maker name or logo is used.

## Controls

Four pages: PEDAL, HIDDEN, PATCH, BENT.

**PEDAL / HIDDEN** are one screen: the pedal on the left (600 px wide since 0.2.0), its hidden layer on a darker panel on the right.
The PEDAL key puts the face on the Q-Links, the HIDDEN key the panel.
Pedal: the left tower Level (In / Wet / Mix), Fx Level with its CV mini knob beside it (how far the patched CV moves it), Depth and its
mini knob, Dynamics (threshold) with FAST / RISE / GATE; the right tower Input (Inst / Line / EU), Rate, Feedback and their mini knobs,
Pitch with NOTE / TONE / V/OCT; the centre Shape (saw / sine / ramp), Algorithm (chorus / ensemble / flange), the four IN jacks and four
OUT jacks (DYN 1/2, PITCH 1/2) with their cables, the EXT switch (SUM / EXT / ALT), the DYN and PITCH LED bars, AUTO and ON footswitches.
Double-tap an IN jack on the face for a big knob that picks its source. The bars and CV LEDs show what the trackers are doing only with
Live Screen (TEST) on; with it off (the default) they stand still, the DYN bar showing its threshold and the PITCH bar the PITCH knob.
HIDDEN panel: Release (AUTO + DYN on the pedal), Ramp (ON + PITCH), Center Note, Ext LFO rate, Width, Level (the plugin's master),
Sync Div, and keys for Set Input Level, Set Center Pitch, Track Tempo, Sync MPC and Live Screen (TEST).

**PATCH** is the patch bay up close. The DYN tracker module on the left (Dynamics, Release, FAST / RISE / GATE, its bar and OUT jacks),
the PITCH tracker on the right (Pitch, Center Note, NOTE / TONE / V/OCT), and between them one strip per CV input: LEVEL, RATE, DEPTH,
FEEDBACK. Each strip has the knob the CV moves, its CV AMOUNT (minus to plus) and three jacks: **tap DYN or PITCH to plug a cable into
the IN jack, tap the IN jack to pull it out.** Red plugs carry DYN, blue plugs PITCH. CV MODE at the foot: SUM (knob + CV), EXT (the
DYN tracker ducks an internal LFO), ALT (knob and amount swap).

**BENT**: Wander, Bit Rot, Starve, Short, Leak, Hum, Word, Bend (BENT GC-66).

Q-Link columns, PEDAL: (Fx Level, Level Auto, Depth, Depth Auto), (Dynamics, Dyn Mode, Auto), (Rate, Rate Auto, Feedback, Fb Auto),
(Pitch, Pitch Mode, On). Level Mode, Input Level, Shape, Algorithm and Auto Mode are touch only. HIDDEN: (Release, Ramp, Set Input Lvl,
Set Center), (Center Note, Ext LFO Rate, Track Tempo, Sync MPC), (Width, Level, Sync Div, Live Screen). PATCH: one column per strip,
(knob, CV amount, source): (Fx Level, Level Auto, Patch Level), (Rate, Rate Auto, Patch Rate), (Depth, Depth Auto, Patch Depth),
(Feedback, Fb Auto, Patch Fback); the tracker knobs there are touch (their Q-Links are on PEDAL and HIDDEN). BENT: (Wander, Bit Rot,
Starve, Short), (Leak, Hum, Word, Bend).
53 parameters. Every control sits on the pedal's own MIDI CC value (docs/CC-MAP.md).

## Knob FX (MPC Sample)

Knobs: Depth, Rate, Level (Fx Level). Shift knobs: Feedback, Dynamics, Algo. The master Level, the status parameters and BENT are not
mappable. Init (program 0) is a clean chorus at Depth 71 %, Rate 1.6 Hz, Mix 50 %, with the dynamics patched into depth: it plays with only
the six knobs. The tracker, patch and BENT controls keep their defaults and need the screen.

## Programs

20: Init, Ducking Ensemble, Rising Rate, Talking Flange, Ring Follow, Animated Vibrato, Targeted Mod, Static Comb, Jet Flange,
Wide Ensemble, V/Oct Sweep, Gate Chop, Alt Invert, Ext Duck, Tape Wobble, Synced Shimmer, and four Bent programs. Level-matched to bypass
(Init -0.2 / +0.2 dB, every program between -4.8 and +3.3 dB); no program self-oscillates, feedback tops out at a bounded, sustained wash.

## CPU and memory

Measured offline on a PC: ensemble with both trackers and four patches 0.66 % of one core, Init 0.45 %; host_sim average 0.52 % of a 128-frame
block. About 45 KB of memory per instance. The MPC's ARM core will be several times slower: not measured there.
Measured: pitch tracker 0.2 cents worst on a sine from 82 Hz to 1 kHz, latency 20 ms for a first note; chorus delay 7..25 ms, ensemble
10..30 ms, flange 0.3..6 ms; the LFO rate map is exact (0.05 Hz .. 819 Hz); the wet at MIX 0 is the dry signal bit for bit.

## Not implemented

MIDI (an effect gets none), a perfect match of the real pedal's rate and depth curves (read from the manual and measured on its photos, not
a real unit), the pedal's footswitch hold gestures (they are the keys on the HIDDEN panel). Live Screen is OFF by default: the bars and CV LEDs stand still unless it is on. It starts a background thread that tells the host about changed status values (at most 200 notifications a second); that background-thread host notification is unverified on hardware and is the family's one known crash suspect, so turn it off if the MPC misbehaves. With it off the plugin makes no host call from any thread but the host's own (after a preset pick the audio thread reports the knobs once); Set Input Level, Set Center Pitch and Track Tempo store their learned values without a notification and the sound follows at once, the screen redraws when the host next asks.

## Status

0.2.1 (2026-12-10): skin only: the status LEDs glow when on and stay dark when off, so a footswitch's state reads at a glance (`tools/led_glow.py`). Built and tested offline 2026-12-10 (validator 0 errors / 0 warnings, host_sim PASS, Q-Links unchanged); tested on the MPC Key 61 (MPC OS 3.10.1.12) on 2026-12-10.

0.2.0: built and tested offline 2026-12-10 (build_all 0 errors / 0 warnings, host_sim 20/20, Knob FX check, desktop editor snapshot,
and a click test in the Windows desktop editor: every PATCH jack, the mode keys and the two top switches change their parameter).
0.2.1 was tested on the MPC Key 61 (MPC OS 3.10.1.12) on 2026-12-10.

## Requirements

MPC OS 3.10.1 or later, with External plugins enabled (Preferences > Enhancements (Beta) > Enable
Enhancements and External Plugin Support). It also runs on the MPC Sample as Knob FX (firmware 1.4.0 or
later; MIDI Config > Dev Enhancements (Beta) > Custom Plug-In Support; install through the microSD card in
SD Card Access mode).

## Contact

Found a bug? Open an issue here with the plugin version, your MPC model and MPC OS version.
Anything else: [support@greasy.wtf](mailto:support@greasy.wtf). New releases and announcements:
[Discord](https://greasy.wtf/discord). Made something with it? We love being tagged:
[X @GreasyCratez](https://x.com/GreasyCratez) · [Instagram @greasy.wtf](https://instagram.com/greasy.wtf),
or post it in #show-and-tell on [Discord](https://greasy.wtf/discord).
All GreasyCratez plugins: [greasy.wtf/cratez](https://greasy.wtf/cratez) and [mpcplug.com](https://mpcplug.com).
The plugins are free. [Leave a tip](https://ko-fi.com/greazy).

## Licence

MIT licence. Copyright (c) 2026 GreasyCratez. No third-party DSP code; Jura, Barlow Semi Condensed, Montserrat and Sedgwick Ave (OFL)
are used for the skin art (licences in tools/fonts).

## Changes

* **0.2.3** (2027-01-01): new look only: the pedal and its panels now lie on a butcher-block desk with wood showing round them. Sound, parameters and Q-Links unchanged.
* **0.2.2** (2026-12-12): picking a preset in the MPC's PRESET menu now moves the knobs on the screen to the preset's values. Before, the sound changed but the knobs kept showing the old settings. Sound and parameters unchanged.
* **0.2.0** (2026-12-10): Renamed Choirz to Choruz (same uid `Chrz`, parameters unchanged, so projects carry over). The pedal face
  is wider (600 px) with bigger knobs, jacks and switches; the CV mini knobs stand beside their big knobs. Fixed: the Level Mode and
  Input Level switches could not be touched (the Fx Level / Rate knob areas lay over them). New PATCH page: the patch bay up close,
  patched by tapping jacks, with the tracker modules beside it; the patch choosers left the HIDDEN panel. Sync Div opens a knob overlay
  (the MPC's menu overlay is blank for plugins). The skin generator now refuses any overlapping touch areas.
* **0.1.0** (2026-12-09): First build: pedal face with the hidden layer beside it, live trackers and patch bay, BENT page, 20 programs.
