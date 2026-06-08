      program data_trans
        Integer stars, str1, str2, str3, str4, str5, str6
        Integer str7
        Integer str_array1(2), str_array2(2)
        Integer str_array3(2), str_array4(2)

        Data  str_array1 /4HDGTc, 4Hlgti/
        Data  STARS /4H****/
        Data  str1 /4HABCD/, str2 /4Herfg/
        Data  str3, str4 /4H321f,4Hvcda/
        Data  str_array2 /4H7chl, 4H0iTh/, str5 /4H1,2\/
        Data  str_array3, str6 /4Hbl12, 4H==@@, 4H++++/
        Data  str7 /4H????/, str_array4 / 4Hz;{}, 4Hnh;./

        print*, stars
        print*, str1
        print*, str2
        print*, str3
        print*, str4
        print*, str5
        print*, str6
        print*, str7
        print*, str_array1
        print*, str_array2
        print*, str_array3
        print*, str_array4
      end