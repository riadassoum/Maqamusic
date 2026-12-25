// Finding a parameter value from typed text when the plug-in cannot.
#pragma once
#include <cmath>
#include <cstdlib>
#include <functional>
#include <string>
#include "host/util.h"

namespace mq::host {

// First number in a display text; "1.2k" counts as 1200. Not locale dependent.
inline bool numberIn(const std::string& s, double& out) {
    for (size_t i = 0; i < s.size(); ++i) {
        bool digit = s[i] >= '0' && s[i] <= '9';
        if (!digit) continue;
        size_t b = i;
        double v = 0, scale = 1;
        for (; i < s.size() && s[i] >= '0' && s[i] <= '9'; ++i) v = v * 10 + (s[i] - '0');
        if (i + 1 < s.size() && (s[i] == '.' || s[i] == ',') && s[i + 1] >= '0' && s[i + 1] <= '9')
            for (++i; i < s.size() && s[i] >= '0' && s[i] <= '9'; ++i) v += (s[i] - '0') * (scale /= 10);
        while (b > 0 && (s[b - 1] == ' ' || s[b - 1] == '.')) --b;
        if (b > 0 && s[b - 1] == '-') v = -v;
        while (i < s.size() && s[i] == ' ') ++i;
        if (i < s.size() && (s[i] == 'k' || s[i] == 'K')) v *= 1000;
        out = v;
        return true;
    }
    return false;
}

// steps > 0: tries every step for the same text, then the nearest number.
// Otherwise bisects, which suits any display that only rises or only falls.
inline bool searchText(const std::string& text, int steps, const std::function<std::string(double)>& show, double& out) {
    std::string want = lower(trimmed(text));
    if (want.empty()) return false;
    double target;
    bool numeric = numberIn(want, target);
    if (steps > 0 && steps <= 512) {
        double bestDist = 1e300;
        int prefix = -1, best = -1;
        for (int i = 0; i <= steps; ++i) {
            std::string t = lower(trimmed(show(double(i) / steps)));
            if (t == want) { out = double(i) / steps; return true; }
            if (prefix < 0 && t.compare(0, want.size(), want) == 0) prefix = i;
            double v;
            if (numeric && numberIn(t, v) && std::fabs(v - target) < bestDist) { bestDist = std::fabs(v - target); best = i; }
        }
        int hit = prefix >= 0 ? prefix : best;
        if (hit < 0) return false;
        out = double(hit) / steps;
        return true;
    }
    double lo, hi;
    if (!numeric || !numberIn(show(0), lo) || !numberIn(show(1), hi)) {
        for (double v : {0.0, 1.0}) if (lower(trimmed(show(v))) == want) { out = v; return true; }
        if (!numeric) return false;
        // "-inf dB" has no number: start just above it
        if (!numberIn(show(1), hi) || !numberIn(show(0.001), lo)) return false;
    }
    bool rising = hi >= lo;
    if (lo == hi || target < std::min(lo, hi) - 1e-9 || target > std::max(lo, hi) + 1e-9) return false;
    double a = 0, b = 1;
    for (int i = 0; i < 40; ++i) {
        double m = (a + b) / 2, v;
        if (!numberIn(show(m), v)) { a = m; continue; }
        if ((v < target) == rising) a = m; else b = m;
    }
    // The display rounds; b is the first value that shows the target.
    out = b;
    return true;
}

}  // namespace mq::host
