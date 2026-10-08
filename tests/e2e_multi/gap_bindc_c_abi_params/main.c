#include <stdio.h>
/* C caller of a BIND(C) procedure: the parameter list here IS the ABI the
 * Fortran definition must expose — plain C pointers to the element type,
 * characters as `char*` with no trailing hidden length argument. */
extern void c_probe(char const *bmat, char const *which, double *x, int n);

int main(void) {
    double x[3] = {0.0, 5.0, 0.0};
    char const bmat[]  = "I";
    char const which[] = "LM";
    c_probe(bmat, which, x, 3);
    printf("%d %g %g\n", (int)x[0], x[1], x[2]);
    return 0;
}
