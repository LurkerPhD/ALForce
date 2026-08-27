      program gap_intrinsics_legacy_variant
c     Discriminating variant for intrinsics_legacy: >40 LOGICAL values
c     in one list-directed WRITE force an ifort 80-column record wrap
c     (40 values of " T"/" F" = 80 chars; the 41st starts a new record).
c     gfortran keeps all 64 on one line (wide record limit).
c     A proxy fix that leaves bare-bool column tracking wrong (or reverts
c     to ftell-based col_pos, which never wraps under a pipe) prints all
c     64 values on one line for ifort and DIFFs against the reference.
      character*(2) ss(8)
      data ss/'ab','AB','0x',',!',' b','# ','zz','Zz'/
      write(*,*) ((llt(ss(i),ss(j)) , i=1,8), j=1,8)
      end
