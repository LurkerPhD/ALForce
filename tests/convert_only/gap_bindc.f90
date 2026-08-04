C CONVERT_ONLY
C BIND(C) procedures must use the C calling convention: no module-name
C mangling.  A C caller must be able to link `c_add` directly, so the
C generated symbol must NOT carry the F2C_ABI_MODULE prefix.
C CHECK: NOT F2C_ABI_MODULE(c_iface, c_add)
C CHECK: HAS void c_add
      module c_iface
        use iso_c_binding
        implicit none
      contains
        subroutine c_add(a, b, res) bind(C)
          integer(c_int), value :: a, b
          integer(c_int), intent(out) :: res
          res = a + b
        end subroutine c_add
      end module c_iface
