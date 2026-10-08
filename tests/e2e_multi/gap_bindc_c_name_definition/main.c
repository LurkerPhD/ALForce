#include <stdio.h>
/* C caller: BIND(C, NAME="c_add_c") guarantees the symbol `c_add_c` with C
 * linkage.  The Fortran identifier is `c_add`; a transpiler that emits the
 * identifier instead of NAME= cannot be linked from here. */
extern void c_add_c(int a, int b, int *res);
int main(void) {
    int r = 0;
    c_add_c(2, 3, &r);
    printf("%d\n", r);
    return 0;
}
