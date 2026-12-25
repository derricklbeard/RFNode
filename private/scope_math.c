/* COTO ARM64. Build with gcc -O3 -fPIC -shared scope_math.c -lm -o scope_math.so */
#include <stdint.h>
#include <math.h>
void window_samples(const int16_t *x, const float *window, float *dst) {
    for(int i=0;i<8192;++i) dst[i] = x[i]*window[i];
}
void levels(const float *fft, uint8_t *out) {
    for(int i=0;i<512;++i) {
        float x=fft[2*i],y=fft[2*i+1];
        float db=255.f+20.f*log10f(fmaxf(1.f,x*x+y*y)/4503599627370496.f);
        out[i]=(uint8_t)fminf(255.f,fmaxf(0.f,db+0.5f));
    }
}
