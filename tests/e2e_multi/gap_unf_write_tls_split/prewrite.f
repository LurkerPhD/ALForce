C prewrite.f — 污染者 TU（在 f2c_convert.txt 中必须排在 main.f 之前）
C
C 该子程序调用 formatted WRITE，导致本编译单元实例化 write_builder
C 的构造函数/析构函数 COMDAT。链接器按对象顺序选取 COMDAT 副本时，
C 若选中本单元的析构，则 main.cpp 中 write_builder 的构造（++）
C 与析构（--）会落在不同的 f2c_write_depth（static thread_local，
C 每编译单元独立）上，造成 depth 泄漏 → 后续 unformatted WRITE 被
C _suppressed 跳过。详见 main.f 头部注释。
      SUBROUTINE PREWRITE
      WRITE(6, '(A)') 'PREWRITE-CALLED'
      RETURN
      END
