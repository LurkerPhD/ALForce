#include <stdio.h>
/* C caller: BIND(C) guarantees c_add links with C linkage (no mangling). */
extern void c_add(int a, int b, int *res);
int main(void) {
    int r = 0;
    c_add(2, 3, &r);
    printf("%d\n", r);
    return 0;
}
