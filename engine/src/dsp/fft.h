// Radix-2 transform, in place.
#pragma once
#include <complex>
#include <vector>
#include "core/util.h"
namespace mq {
struct Fft {
    int n = 0;
    std::vector<std::complex<float>> tw;
    std::vector<int> rev;
    void prepare(int size) {
        n = size;
        tw.resize((size_t)n / 2);
        for (int i = 0; i < n / 2; ++i) tw[(size_t)i] = std::polar(1.0f, (float)(-2 * kPi * i / n));
        rev.resize((size_t)n);
        int bits = 0;
        while (1 << bits < n) ++bits;
        for (int i = 0; i < n; ++i) { int r = 0; for (int b = 0; b < bits; ++b) if (i >> b & 1) r |= 1 << (bits - 1 - b); rev[(size_t)i] = r; }
    }
    void run(std::complex<float>* x, bool inverse) const {
        for (int i = 0; i < n; ++i) if (rev[(size_t)i] > i) std::swap(x[i], x[rev[(size_t)i]]);
        for (int len = 2; len <= n; len <<= 1) {
            int h = len / 2, st = n / len;
            for (int i = 0; i < n; i += len)
                for (int k = 0; k < h; ++k) {
                    std::complex<float> w = tw[(size_t)(k * st)];
                    if (inverse) w = std::conj(w);
                    float re = x[i + k + h].real() * w.real() - x[i + k + h].imag() * w.imag(), im = x[i + k + h].real() * w.imag() + x[i + k + h].imag() * w.real();
                    std::complex<float> v(re, im), u = x[i + k];
                    x[i + k] = u + v;
                    x[i + k + h] = u - v;
                }
        }
    }
};
}  // namespace mq
