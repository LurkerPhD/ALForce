c     multi_common_all — COMMON block accumulation + shared library
c
c     Tests:
c       1. COMMON /data/ declared in 3 files with DIFFERENT variable layouts
c       2. common_blocks.cpp contains ALL COMMON symbols (including from broken.f)
c       3. Longest declaration (broken.f: 4 vars) determines buffer size
c       4. common_blocks.cpp built as shared library, linked with
c          -Wl,--allow-multiple-definition so both .so and main program
c          can contain the same COMMON block symbols
c
c     Layout:
c       main.f   — PROGRAM, calls set_data(), show_data()
c       setter.f — declares COMMON /data/ [a, b] (converted to C++)
c       reader.f — declares COMMON /data/ [x, y, z] (converted to C++)
c       broken.f — declares COMMON /data/ [p, q, r, s] (NOT converted, parse error)
c
c     Expected: common_blocks.cpp has data_ char[32] (4 vars × 8 bytes each)
c     (under --int8 --real8, each INTEGER/REAL is 8 bytes)
      program main
      call set_data()
      call show_data()
      write(6, '(a)') 'multi_common_all done'
      end
