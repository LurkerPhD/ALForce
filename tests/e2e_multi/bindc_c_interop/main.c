#include <stdio.h>
/* C caller: BIND(C) guarantees these link with C linkage (no mangling).
 * c_add uses VALUE (by-value) params -> C ints.
 * c_mul uses plain (by-address) params -> C pointers. */
extern void c_add(int a, int b, int *res);
extern void c_mul(int *a, int *b, int *res);
int main(void) {
    int r = 0, x = 4, y = 5;
    c_add(2, 3, &r);
    printf("%d\n", r);
    c_mul(&x, &y, &r);
    printf("%d\n", r);
    return 0;
}
