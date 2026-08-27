! gap_size_module_fixed_array_variant — converted subroutine: SIZE()
! inquiry with explicit DIM on a NON-SQUARE fixed-size module array
! (ARR(2,5) from gap_size_variant_mod), plus a flat-view subscript
! access ARR(1,2) so a multidimensional re-declaration proxy fails.
subroutine check_variant()
  use gap_size_variant_mod, only: arr
  implicit none
  ! Distinct per-dim extents: a flat-C-array size overload that can only
  ! answer the total element count (10) fails SIZE(arr,1)=2 / SIZE(arr,2)=5.
  if (size(arr, 1) /= 2 .or. size(arr, 2) /= 5 .or. size(arr) /= 10) then
    write(6, '(a)') 'FAIL'
  ! Subscript access on the same flat column-major view: the multidimensional
  ! re-declaration proxy (extern T ...[2][5]) cannot compile the flattened
  ! arr[...] subscript lowering emits → BUILD_FAIL.
  else if (arr(1, 2) /= 3.5d0) then
    write(6, '(a)') 'FAIL'
  else
    write(6, '(a)') 'PASS'
  endif
end subroutine check_variant
