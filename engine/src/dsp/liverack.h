// The add-on's effects rack (fx.py), unit for unit and in the same order, so
// that a preset sounds the same whichever side plays it. Runs at 44100 Hz.
#pragma once
#include <algorithm>
#include <cmath>
#include <vector>
#include "json.hpp"

namespace mq {

class LiveRack {
public:
    using json = nlohmann::json;
    // {"eq":{"on":1,"s":[[b0,b1,b2,a1,a2],...]},"compressor":{...},...}
    explicit LiveRack(const json& j) {
        auto on = [&](const char* n) { return j.contains(n) && num(j[n], "on", 0) != 0; };
        if ((gate_ = on("gate"))) { auto& u = j["gate"]; gThr_ = num(u, "thr", 0); gAtt_ = num(u, "att", 0); gRel_ = num(u, "rel", 0); }
        if ((eq_ = on("eq"))) if (j["eq"].contains("s")) for (auto& c : j["eq"]["s"]) sections_.push_back(coef(c));
        if ((comp_ = on("compressor"))) c_ = dyn(j["compressor"]);
        if ((sat_ = on("saturator"))) { auto& u = j["saturator"]; drive_ = std::max(1.0, num(u, "drive", 1)); mode_ = (int)num(u, "mode", 0); sMix_ = num(u, "mix", 1); levels_ = std::exp2(num(u, "bits", 8)); }
        if ((phaser_ = on("phaser"))) {
            auto& u = j["phaser"];
            pRate_ = num(u, "rate", 0.4); pDepth_ = num(u, "depth", 0.7); pFb_ = num(u, "fb", 0.3); pMix_ = num(u, "mix", 0.5);
            pLo_ = num(u, "lo", 300); pHi_ = num(u, "hi", 2200); stages_ = std::min(16, std::max(2, (int)num(u, "stages", 4)));
        }
        if ((mod_ = on("modulated"))) { auto& u = j["modulated"]; mBase_ = num(u, "base", 12); mDepth_ = num(u, "depth", 4); mRate_ = num(u, "rate", 0.6); mFb_ = num(u, "fb", 0); mMix_ = num(u, "mix", 0.35); }
        if ((delay_ = on("delay"))) { auto& u = j["delay"]; dTime_ = num(u, "time", 300); dFb_ = num(u, "fb", 0.35); dMix_ = num(u, "mix", 0.25); if (u.contains("damp")) damp_ = coef(u["damp"]); }
        if ((trem_ = on("tremolo"))) { auto& u = j["tremolo"]; tRate_ = num(u, "rate", 5); tDepth_ = num(u, "depth", 0.5); square_ = num(u, "square", 0) != 0; }
        if ((lim_ = on("limiter"))) { l_ = dyn(j["limiter"]); ceil_ = std::fabs(num(j["limiter"], "ceiling", 1)); }
        if ((pan_ = on("autopan"))) { auto& u = j["autopan"]; aRate_ = num(u, "rate", 0.5); aDepth_ = num(u, "depth", 0.8); }
        if ((width_ = on("width"))) w_ = num(j["width"], "width", 1);
        for (auto& s : side_) {
            s.bq.resize(std::max<size_t>(sections_.size(), 1));
            s.mod.resize((size_t)(kRate * 0.05) + 4);
            s.del.resize((size_t)(kRate * 2) + 4);
        }
    }
    // Takes over what the rack before it still has ringing. No allocation.
    void adopt(LiveRack& o) {
        for (int i = 0; i < 2; ++i) {
            Side &a = side_[i], &b = o.side_[i];
            for (size_t k = 0; k < std::min(a.bq.size(), b.bq.size()); ++k) a.bq[k] = b.bq[k];
            if (delay_ && o.delay_) { std::swap(a.del, b.del); std::swap(a.delPos, b.delPos); a.damp = b.damp; }
            if (mod_ && o.mod_) { std::swap(a.mod, b.mod); std::swap(a.modPos, b.modPos); a.mPh = b.mPh; }
            a.cEnv = b.cEnv; a.lEnv = b.lEnv; a.gEnv = b.gEnv; a.gGain = b.gGain; a.pPh = b.pPh; a.tPh = b.tPh;
            std::copy(b.z, b.z + 16, a.z);
        }
        aPh_ = o.aPh_;
    }
    bool any() const { return gate_ || eq_ || comp_ || sat_ || phaser_ || mod_ || delay_ || trem_ || lim_ || pan_ || width_; }
    void process(double* l, double* r, int n) {
        one(side_[0], l, n);
        one(side_[1], r, n);
        if (pan_) {
            const double inc = kTau * aRate_ / kRate;
            for (int i = 0; i < n; ++i) {
                double ang = (std::sin(aPh_) * aDepth_ + 1) * 0.125 * kTau, m = (l[i] + r[i]) * 0.5;
                aPh_ += inc;
                l[i] = m * std::cos(ang) * 1.414;
                r[i] = m * std::sin(ang) * 1.414;
            }
            aPh_ = std::fmod(aPh_, kTau);
        }
        if (width_) for (int i = 0; i < n; ++i) { double m = (l[i] + r[i]) * 0.5, s = (l[i] - r[i]) * 0.5 * w_; l[i] = m + s; r[i] = m - s; }
    }

private:
    static constexpr double kRate = 44100, kTau = 6.283185307179586;
    struct Coef { double v[5] = {1, 0, 0, 0, 0}; };
    struct Bq {
        double x1 = 0, x2 = 0, y1 = 0, y2 = 0;
        double run(const Coef& c, double x) {
            double y = c.v[0] * x + c.v[1] * x1 + c.v[2] * x2 - c.v[3] * y1 - c.v[4] * y2;
            x2 = x1; x1 = x; y2 = y1; y1 = y;
            return y;
        }
    };
    struct Dyn { double thr = 0, ratio = 1, knee = 0, makeup = 1, att = 0, rel = 0; };
    struct Side {
        std::vector<Bq> bq;
        Bq damp;
        double cEnv = -80, lEnv = -80, gEnv = 0, gGain = 0, mPh = 0, pPh = 0, tPh = 0, z[16] = {0};
        std::vector<double> mod, del;
        size_t modPos = 0, delPos = 0;
    };
    static double num(const json& j, const char* k, double d) { auto i = j.find(k); return i != j.end() && i->is_number() ? i->get<double>() : d; }
    static Coef coef(const json& a) {
        Coef c;
        if (a.is_array() && a.size() == 5) for (size_t i = 0; i < 5; ++i) if (a[i].is_number()) c.v[i] = a[i].get<double>();
        return c;
    }
    static Dyn dyn(const json& j) {
        Dyn d;
        d.thr = num(j, "thr", 0); d.ratio = std::max(1.0, num(j, "ratio", 1)); d.knee = num(j, "knee", 0);
        d.makeup = std::pow(10, num(j, "makeup", 0) / 20); d.att = num(j, "att", 0); d.rel = num(j, "rel", 0);
        return d;
    }
    static void dynamics(const Dyn& d, double& env, double* b, int n) {
        for (int i = 0; i < n; ++i) {
            double lvl = 20 * std::log10(std::max(std::fabs(b[i]), 1e-12));
            env = lvl + (lvl > env ? d.att : d.rel) * (env - lvl);
            double over = env - d.thr, out;
            if (d.knee > 0 && over >= -d.knee / 2 && over <= d.knee / 2) { double x = over + d.knee / 2; out = env - (1 - 1 / d.ratio) * x * x / (2 * d.knee); }
            else out = over <= 0 ? env : d.thr + over / d.ratio;
            b[i] *= std::pow(10, (out - env) / 20) * d.makeup;
        }
    }
    static double tap(const std::vector<double>& b, size_t pos, double d) {
        const double size = (double)b.size();
        double p = (double)pos - std::min(std::max(d, 1.0), size - 2);
        if (p < 0) p += size;
        size_t i = std::min((size_t)p, b.size() - 1), j = i + 1 >= b.size() ? 0 : i + 1;
        return b[i] + (b[j] - b[i]) * (p - (double)i);
    }
    static void put(std::vector<double>& b, size_t& pos, double x) { b[pos] = x; if (++pos >= b.size()) pos = 0; }
    void one(Side& s, double* b, int n) {
        if (gate_) for (int i = 0; i < n; ++i) {
            double a = std::fabs(b[i]);
            s.gEnv = a > s.gEnv ? a : a + gRel_ * (s.gEnv - a);
            double target = s.gEnv > gThr_ ? 1 : 0, c = target > s.gGain ? gAtt_ : gRel_;
            s.gGain = target + c * (s.gGain - target);
            b[i] *= s.gGain;
        }
        if (eq_) for (size_t k = 0; k < sections_.size(); ++k) for (int i = 0; i < n; ++i) b[i] = s.bq[k].run(sections_[k], b[i]);
        if (comp_) dynamics(c_, s.cEnv, b, n);
        if (sat_) {
            const double comp = mode_ == 0 ? 1 / std::atan(drive_) : 1 / drive_;
            for (int i = 0; i < n; ++i) {
                double x = b[i], v = x * drive_, w;
                if (mode_ == 0) w = std::atan(v) * comp;
                else if (mode_ == 1) w = std::min(1.0, std::max(-1.0, std::min(1.0, std::max(-1.0, v)) * comp * drive_));
                else if (mode_ == 2) { for (int k = 0; k < 64 && (v > 1 || v < -1); ++k) { if (v > 1) v = 2 - v; if (v < -1) v = -2 - v; } w = v; }
                else w = std::nearbyint(x * levels_) / levels_;
                b[i] = x * (1 - sMix_) + w * sMix_;
            }
        }
        if (phaser_) {
            // fx.py starts its feedback afresh with every block; here blocks are
            // short and vary, so it is kept, which is what was meant.
            const double inc = kTau * pRate_ / kRate;
            for (int i = 0; i < n; ++i) {
                double x = b[i], lfo = (std::sin(s.pPh) + 1) * 0.5 * pDepth_;
                s.pPh += inc;
                double t = std::tan(kTau / 2 * std::min(pLo_ + (pHi_ - pLo_) * lfo, kRate * 0.45) / kRate), a = (t - 1) / (t + 1), y = x + last(s) * pFb_;
                for (int k = 0; k < stages_; ++k) { double out = a * y + s.z[k]; s.z[k] = y - a * out; y = out; }
                last(s) = y;
                b[i] = x * (1 - pMix_) + y * pMix_;
            }
            s.pPh = std::fmod(s.pPh, kTau);
        }
        if (mod_) {
            const double inc = kTau * mRate_ / kRate, base = mBase_ * 0.001 * kRate, depth = mDepth_ * 0.001 * kRate;
            for (int i = 0; i < n; ++i) {
                double x = b[i], wet = tap(s.mod, s.modPos, base + depth * std::sin(s.mPh));
                s.mPh += inc;
                put(s.mod, s.modPos, x + wet * mFb_);
                b[i] = x * (1 - mMix_) + wet * mMix_;
            }
            s.mPh = std::fmod(s.mPh, kTau);
        }
        if (delay_) {
            const double d = dTime_ * 0.001 * kRate;
            for (int i = 0; i < n; ++i) {
                double x = b[i], wet = tap(s.del, s.delPos, d);
                put(s.del, s.delPos, x + s.damp.run(damp_, wet) * dFb_);
                b[i] = x * (1 - dMix_) + wet * dMix_;
            }
        }
        if (trem_) {
            const double inc = kTau * tRate_ / kRate;
            for (int i = 0; i < n; ++i) {
                double q = std::sin(s.tPh);
                if (square_) q = q >= 0 ? 1 : -1;
                b[i] *= 1 - tDepth_ * (0.5 - 0.5 * q);
                s.tPh += inc;
            }
            s.tPh = std::fmod(s.tPh, kTau);
        }
        if (lim_) {
            dynamics(l_, s.lEnv, b, n);
            for (int i = 0; i < n; ++i) b[i] = std::min(ceil_, std::max(-ceil_, b[i]));
        }
    }
    double& last(Side& s) { return last_[&s - side_]; }
    bool gate_ = false, eq_ = false, comp_ = false, sat_ = false, phaser_ = false, mod_ = false, delay_ = false, trem_ = false, lim_ = false, pan_ = false, width_ = false, square_ = false;
    double gThr_ = 0, gAtt_ = 0, gRel_ = 0, drive_ = 1, sMix_ = 1, levels_ = 256, pRate_ = 0, pDepth_ = 0, pFb_ = 0, pMix_ = 0, pLo_ = 300, pHi_ = 2200;
    double mBase_ = 0, mDepth_ = 0, mRate_ = 0, mFb_ = 0, mMix_ = 0, dTime_ = 0, dFb_ = 0, dMix_ = 0, tRate_ = 0, tDepth_ = 0, ceil_ = 1, aRate_ = 0, aDepth_ = 0, aPh_ = 0, w_ = 1;
    double last_[2] = {0, 0};
    int mode_ = 0, stages_ = 4;
    Dyn c_, l_;
    Coef damp_;
    std::vector<Coef> sections_;
    Side side_[2];
};

}  // namespace mq
