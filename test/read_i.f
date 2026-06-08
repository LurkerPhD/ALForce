      program read_Ex2001
        integer i
        parameter(i=3)
        READ(1235,'(i10)'),da !可转最大宽度为10
        READ(1235,'(i)'),da !fable不支持转换自适应格式的i宽度需要在i后补充宽度
      end 