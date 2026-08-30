module arr_header
integer, parameter :: n = 3
integer, public :: arr(3) = (/10, 20, 30/)
integer, public :: sc = 5
contains
subroutine bump(i)
integer i
arr(i) = arr(i) + 1
sc = sc + 1
end
end

program main
use arr_header, only: arr, n, bump, sc
implicit none

call bump(2)
print*, arr(1), arr(2), arr(3)
print*, sc, n
end
