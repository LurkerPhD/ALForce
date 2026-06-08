      Subroutine SDLLFR
      integer mode,sstr,send,slen,delim, &
        typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl
      print*, "SDLLFR"
      Entry SDLCFN (mode,sstr,send,slen,delim, &
                    typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl)
      print*, "SDLCFN"
      end
      program main
        implicit none
        integer mode,sstr,send,slen,delim, &
        typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl
        call SDLCFN(mode,sstr,send,slen,delim, &
        typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl)
        call SDLLFR
      end program main