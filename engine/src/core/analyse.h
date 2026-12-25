// Off-line questions about a recording: where notes begin, where nothing
// sounds and which pitch is held.
#pragma once
#include <vector>
namespace mq {
struct PitchSpan { double start, end, hz; int key; double cents; };
struct Analysis {
    std::vector<double> onsets;
    std::vector<std::pair<double, double>> silence;
    std::vector<PitchSpan> pitch;
    double hz = 0;       // median pitch, 0 when none was found
    double peakDb = -150;
};
// Fundamental of a short window, 0 when there is none; for 55 to 1600 Hz.
double pitchOf(const float* x, int n, double rate);
Analysis analyseAudio(const std::vector<float>& mono, double rate, double silenceDb);
}
