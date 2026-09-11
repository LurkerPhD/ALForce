/*  Driver for the code-address reproduction.

    Runs the SAME object code at a controlled address and reports seconds per
    call.  A padding section is linked immediately before dhry.o, moving only
    dhry_ (and the trivial lsame/xerbla stand-ins after it) while main() stays
    fixed — see run.sh, which prints both addresses to prove that.

    The measurement is CPU time, not wall: the effect is a fetch stall inside
    the process, so CPU time is the right observable and is immune to other
    load on the machine.
*/

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

extern void dhry_(const int *, const double *, const int *, const double *,
                  double *);

static double cpu_now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
    return (double)ts.tv_sec + 1e-9 * (double)ts.tv_nsec;
}

int main(int argc, char **argv) {
    const int m = 2000;
    const int lda = 2000;
    int reps = argc > 1 ? atoi(argv[1]) : 50;

    double *A = (double *)malloc((size_t)m * lda * sizeof(double));
    double *x = (double *)malloc((size_t)m * sizeof(double));
    double *y = (double *)malloc((size_t)m * sizeof(double));
    if (!A || !x || !y) {
        fprintf(stderr, "allocation failed\n");
        return 2;
    }
    for (long i = 0; i < (long)m * lda; i++) A[i] = (double)(i % 7) * 0.125;
    for (int i = 0; i < m; i++) x[i] = (double)(i % 5) * 0.25;
    memset(y, 0, (size_t)m * sizeof(double));

    dhry_(&m, A, &lda, x, y);           /* warm up: page in A */

    double t0 = cpu_now();
    for (int r = 0; r < reps; r++) dhry_(&m, A, &lda, x, y);
    double t1 = cpu_now();

    printf("%.6f\n", (t1 - t0) / reps);
    fprintf(stderr, "checksum %.6f\n", y[123]);
    return 0;
}
