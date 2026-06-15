// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Array Descriptors (1D, 2D, 3D)
// All operators expanded inline. Auto-generated for correctness.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdint>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <new>
#include <type_traits>

// Forward declaration: data_var<T> defined in f2c_data.h (included before this via common.h)
// Constructor overloads below accept data_var<T>* for DATA-initialized arrays.
namespace f2c {
template<typename T> struct data_var;
}

namespace f2c {

// ═══════════════════════════════════════════════════════════
//  arr1d<T>
// ═══════════════════════════════════════════════════════════

template<typename T>
struct arr1d {
    T* data=nullptr; f2c_integer extent=0, lbound=1, stride=1; bool owns=false;
    arr1d()=default;
    arr1d(T* p,f2c_integer n,f2c_integer lb=1):data(p),extent(n),lbound(lb),stride(1),owns(false){}
    // Accept DATA-initialized arrays (data_var<T>[] -> T* via operator&)
    arr1d(data_var<T>* p,f2c_integer n,f2c_integer lb=1):data(&(*p)),extent(n),lbound(lb),stride(1),owns(false){}
    static arr1d view(T* p,f2c_integer n,f2c_integer lb,f2c_integer st){arr1d r;r.data=p;r.extent=n;r.lbound=lb;r.stride=st;return r;}
    ~arr1d(){if(owns&&data){delete[] data;}}
    arr1d(const arr1d&)=delete; arr1d& operator=(const arr1d&)=delete;
    arr1d(arr1d&&o)noexcept:data(o.data),extent(o.extent),lbound(o.lbound),stride(o.stride),owns(o.owns){o.data=nullptr;o.owns=false;}
    arr1d& operator=(arr1d&&o)noexcept{if(this!=&o){if(owns&&data)delete[] data;data=o.data;extent=o.extent;lbound=o.lbound;stride=o.stride;owns=o.owns;o.data=nullptr;o.owns=false;}return*this;}
    T& at(f2c_integer i){return data[(i-lbound)*stride];}
    const T& at(f2c_integer i)const{return data[(i-lbound)*stride];}
    T& operator()(f2c_integer i){return at(i);}
    const T& operator()(f2c_integer i)const{return at(i);}
    T& operator[](f2c_integer i){return data[i*stride];}
    const T& operator[](f2c_integer i)const{return data[i*stride];}
    bool allocate(f2c_integer n){if(owns&&data)delete[] data;data=new(std::nothrow)T[n];if(!data){extent=0;owns=false;return false;}extent=n;lbound=1;stride=1;owns=true;if constexpr(std::is_scalar_v<T>)std::memset(data,0,n*sizeof(T));return true;}
    void deallocate(){if(owns&&data){delete[] data;data=nullptr;extent=0;owns=false;}}
    f2c_integer size()const{return extent;}
    f2c_integer lbound_val()const{return lbound;}
    f2c_integer ubound_val()const{return lbound+(extent-1)*stride;}
    arr1d slice(f2c_integer i1,f2c_integer i2,f2c_integer step=1)const{f2c_integer zb=(i1-lbound)/stride,ze=(i2-lbound)/stride;if(zb<0)zb=0;f2c_integer mz=extent-1;if(ze>mz)ze=mz;if(zb>ze)return arr1d();return view(data+zb*stride,(ze-zb)/step+1,i1,stride*step);}
    void assign_from(const T* src,f2c_integer n){f2c_integer cn=n<extent?n:extent;for(f2c_integer i=0;i<cn;i++)data[i*stride]=src[i];}
    arr1d& operator+=(const arr1d& o){f2c_integer n=extent<o.extent?extent:o.extent;for(f2c_integer i=0;i<n;i++)at(i+lbound)+=o.at(i+o.lbound);return*this;}
    arr1d& operator-=(const arr1d& o){f2c_integer n=extent<o.extent?extent:o.extent;for(f2c_integer i=0;i<n;i++)at(i+lbound)-=o.at(i+o.lbound);return*this;}
    arr1d& operator*=(const arr1d& o){f2c_integer n=extent<o.extent?extent:o.extent;for(f2c_integer i=0;i<n;i++)at(i+lbound)*=o.at(i+o.lbound);return*this;}
    arr1d& operator/=(const arr1d& o){f2c_integer n=extent<o.extent?extent:o.extent;for(f2c_integer i=0;i<n;i++)at(i+lbound)/=o.at(i+o.lbound);return*this;}
    arr1d& operator+=(T s){for(f2c_integer i=0;i<extent;i++)at(i+lbound)+=s;return*this;}
    arr1d& operator-=(T s){for(f2c_integer i=0;i<extent;i++)at(i+lbound)-=s;return*this;}
    arr1d& operator*=(T s){for(f2c_integer i=0;i<extent;i++)at(i+lbound)*=s;return*this;}
    arr1d& operator/=(T s){for(f2c_integer i=0;i<extent;i++)at(i+lbound)/=s;return*this;}
};

template<typename T> arr1d<T> operator+(const arr1d<T>&a,const arr1d<T>&b){arr1d<T>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)+b(i+1);return r;}
template<typename T> arr1d<T> operator-(const arr1d<T>&a,const arr1d<T>&b){arr1d<T>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)-b(i+1);return r;}
template<typename T> arr1d<T> operator*(const arr1d<T>&a,const arr1d<T>&b){arr1d<T>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)*b(i+1);return r;}
template<typename T> arr1d<T> operator/(const arr1d<T>&a,const arr1d<T>&b){arr1d<T>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)/b(i+1);return r;}
template<typename T> arr1d<T> operator-(const arr1d<T>&a){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=-a(i+1);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator+(const arr1d<T>&a,S s){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)+static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator-(const arr1d<T>&a,S s){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)-static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator*(const arr1d<T>&a,S s){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)*static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator/(const arr1d<T>&a,S s){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)/static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator+(S s,const arr1d<T>&a){return a+static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator*(S s,const arr1d<T>&a){return a*static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator-(S s,const arr1d<T>&a){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)-a(i+1);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<T> operator/(S s,const arr1d<T>&a){arr1d<T>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)/a(i+1);return r;}
template<typename T> arr1d<f2c_logical> operator>(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)>b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator>(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)>static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator>(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)>a(i+1)?-1:0;return r;}
template<typename T> arr1d<f2c_logical> operator<(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)<b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator<(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)<static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator<(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)<a(i+1)?-1:0;return r;}
template<typename T> arr1d<f2c_logical> operator>=(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)>=b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator>=(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)>=static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator>=(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)>=a(i+1)?-1:0;return r;}
template<typename T> arr1d<f2c_logical> operator<=(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)<=b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator<=(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)<=static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator<=(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)<=a(i+1)?-1:0;return r;}
template<typename T> arr1d<f2c_logical> operator==(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)==b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator==(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)==static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator==(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)==a(i+1)?-1:0;return r;}
template<typename T> arr1d<f2c_logical> operator!=(const arr1d<T>&a,const arr1d<T>&b){arr1d<f2c_logical>r;f2c_integer n=a.extent<b.extent?a.extent:b.extent;r.allocate(n);for(f2c_integer i=0;i<n;i++)r(i+1)=a(i+1)!=b(i+1)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator!=(const arr1d<T>&a,S s){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=a(i+1)!=static_cast<T>(s)?-1:0;return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr1d<f2c_logical> operator!=(S s,const arr1d<T>&a){arr1d<f2c_logical>r;r.allocate(a.extent);for(f2c_integer i=0;i<a.extent;i++)r(i+1)=static_cast<T>(s)!=a(i+1)?-1:0;return r;}

// Element-wise power for arr1d (a ** integer)
template<typename T> arr1d<T> pow_int(const arr1d<T>& a, f2c_integer m){
    arr1d<T> r; r.allocate(a.extent);
    for(f2c_integer i=0;i<a.extent;i++) r(i+1)=f2c::pow_int(a(i+1),m);
    return r;
}

// ═══════════════════════════════════════════════════════════
//  arr2d<T>
// ═══════════════════════════════════════════════════════════

template<typename T>
struct arr2d {
    T* data=nullptr; f2c_integer ext1=0,ext2=0,lb1=1,lb2=1,s1=1,s2=0; bool owns=false;
    arr2d()=default;
    arr2d(T* p,f2c_integer d1,f2c_integer d2,f2c_integer l1=1,f2c_integer l2=1):data(p),ext1(d1),ext2(d2),lb1(l1),lb2(l2),s1(1),s2(d1),owns(false){}
    // Accept DATA-initialized arrays (data_var<T>[] -> T* via operator&)
    arr2d(data_var<T>* p,f2c_integer d1,f2c_integer d2,f2c_integer l1=1,f2c_integer l2=1):data(&(*p)),ext1(d1),ext2(d2),lb1(l1),lb2(l2),s1(1),s2(d1),owns(false){}
    static arr2d view(T* p,f2c_integer d1,f2c_integer d2,f2c_integer l1,f2c_integer l2,f2c_integer st1,f2c_integer st2){arr2d r;r.data=p;r.ext1=d1;r.ext2=d2;r.lb1=l1;r.lb2=l2;r.s1=st1;r.s2=st2;return r;}
    ~arr2d(){if(owns&&data)delete[] data;}
    arr2d(const arr2d&)=delete; arr2d& operator=(const arr2d&)=delete;
    arr2d(arr2d&&o)noexcept:data(o.data),ext1(o.ext1),ext2(o.ext2),lb1(o.lb1),lb2(o.lb2),s1(o.s1),s2(o.s2),owns(o.owns){o.data=nullptr;o.owns=false;}
    arr2d& operator=(arr2d&&o)noexcept{if(this!=&o){if(owns&&data)delete[] data;data=o.data;ext1=o.ext1;ext2=o.ext2;lb1=o.lb1;lb2=o.lb2;s1=o.s1;s2=o.s2;owns=o.owns;o.data=nullptr;o.owns=false;}return*this;}
    T& at(f2c_integer i,f2c_integer j){return data[(i-lb1)*s1+(j-lb2)*s2];}
    const T& at(f2c_integer i,f2c_integer j)const{return data[(i-lb1)*s1+(j-lb2)*s2];}
    T& operator()(f2c_integer i,f2c_integer j){return at(i,j);}
    const T& operator()(f2c_integer i,f2c_integer j)const{return at(i,j);}
    bool allocate(f2c_integer n1,f2c_integer n2){if(owns&&data)delete[] data;size_t t=(size_t)n1*n2;data=new(std::nothrow)T[t];if(!data){owns=false;return false;}ext1=n1;ext2=n2;lb1=1;lb2=1;s1=1;s2=n1;owns=true;if constexpr(std::is_scalar_v<T>)std::memset(data,0,t*sizeof(T));return true;}
    void deallocate(){if(owns&&data){delete[] data;data=nullptr;owns=false;}}
    f2c_integer size()const{return ext1*ext2;}
    f2c_integer size(f2c_integer d)const{return d==1?ext1:ext2;}
    f2c_integer lbound(f2c_integer d)const{return d==1?lb1:lb2;}
    f2c_integer ubound(f2c_integer d)const{return d==1?lb1+(ext1-1)*s1:lb2+(ext2-1)*s2;}
    arr1d<T> slice_row(f2c_integer i)const{return arr1d<T>::view(data+(i-lb1)*s1,ext2,lb2,s2);}
    arr1d<T> slice_col(f2c_integer j)const{return arr1d<T>::view(data+(j-lb2)*s2,ext1,lb1,s1);}
    arr2d slice_rows(f2c_integer i1,f2c_integer i2)const{f2c_integer zb1=(i1-lb1)/s1,zb2=(i2-lb1)/s1;if(zb1<0)zb1=0;f2c_integer mz=ext1-1;if(zb2>mz)zb2=mz;return view(data+zb1*s1,zb2-zb1+1,ext2,i1,lb2,s1,s2);}
    arr2d slice_cols(f2c_integer j1,f2c_integer j2)const{f2c_integer zb1=(j1-lb2)/s2,zb2=(j2-lb2)/s2;if(zb1<0)zb1=0;f2c_integer mz=ext2-1;if(zb2>mz)zb2=mz;return view(data+zb1*s2,ext1,zb2-zb1+1,lb1,j1,s1,s2);}
    arr2d& operator+=(const arr2d& o){for(f2c_integer j=0;j<ext2&&j<o.ext2;j++)for(f2c_integer i=0;i<ext1&&i<o.ext1;i++)at(i+lb1,j+lb2)+=o.at(i+o.lb1,j+o.lb2);return*this;}
    arr2d& operator-=(const arr2d& o){for(f2c_integer j=0;j<ext2&&j<o.ext2;j++)for(f2c_integer i=0;i<ext1&&i<o.ext1;i++)at(i+lb1,j+lb2)-=o.at(i+o.lb1,j+o.lb2);return*this;}
    arr2d& operator*=(const arr2d& o){for(f2c_integer j=0;j<ext2&&j<o.ext2;j++)for(f2c_integer i=0;i<ext1&&i<o.ext1;i++)at(i+lb1,j+lb2)*=o.at(i+o.lb1,j+o.lb2);return*this;}
    arr2d& operator/=(const arr2d& o){for(f2c_integer j=0;j<ext2&&j<o.ext2;j++)for(f2c_integer i=0;i<ext1&&i<o.ext1;i++)at(i+lb1,j+lb2)/=o.at(i+o.lb1,j+o.lb2);return*this;}
    arr2d& operator+=(T s){for(f2c_integer k=0;k<ext1*ext2;k++)data[k]+=s;return*this;}
    arr2d& operator-=(T s){for(f2c_integer k=0;k<ext1*ext2;k++)data[k]-=s;return*this;}
    arr2d& operator*=(T s){for(f2c_integer k=0;k<ext1*ext2;k++)data[k]*=s;return*this;}
    arr2d& operator/=(T s){for(f2c_integer k=0;k<ext1*ext2;k++)data[k]/=s;return*this;}
};

template<typename T> arr2d<T> operator+(const arr2d<T>&a,const arr2d<T>&b){arr2d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)+b(i+1,j+1);return r;}
template<typename T> arr2d<T> operator-(const arr2d<T>&a,const arr2d<T>&b){arr2d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)-b(i+1,j+1);return r;}
template<typename T> arr2d<T> operator*(const arr2d<T>&a,const arr2d<T>&b){arr2d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)*b(i+1,j+1);return r;}
template<typename T> arr2d<T> operator/(const arr2d<T>&a,const arr2d<T>&b){arr2d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)/b(i+1,j+1);return r;}
template<typename T> arr2d<T> operator-(const arr2d<T>&a){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=-a(i+1,j+1);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator+(const arr2d<T>&a,S s){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=a(i+1,j+1)+static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator-(const arr2d<T>&a,S s){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=a(i+1,j+1)-static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator*(const arr2d<T>&a,S s){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=a(i+1,j+1)*static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator/(const arr2d<T>&a,S s){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=a(i+1,j+1)/static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator+(S s,const arr2d<T>&a){return a+static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator*(S s,const arr2d<T>&a){return a*static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator-(S s,const arr2d<T>&a){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=static_cast<T>(s)-a(i+1,j+1);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr2d<T> operator/(S s,const arr2d<T>&a){arr2d<T>r;r.allocate(a.ext1,a.ext2);for(f2c_integer j=0;j<a.ext2;j++)for(f2c_integer i=0;i<a.ext1;i++)r(i+1,j+1)=static_cast<T>(s)/a(i+1,j+1);return r;}
template<typename T> arr2d<f2c_logical> operator>(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)>b(i+1,j+1)?-1:0;return r;}
template<typename T> arr2d<f2c_logical> operator<(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)<b(i+1,j+1)?-1:0;return r;}
template<typename T> arr2d<f2c_logical> operator>=(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)>=b(i+1,j+1)?-1:0;return r;}
template<typename T> arr2d<f2c_logical> operator<=(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)<=b(i+1,j+1)?-1:0;return r;}
template<typename T> arr2d<f2c_logical> operator==(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)==b(i+1,j+1)?-1:0;return r;}
template<typename T> arr2d<f2c_logical> operator!=(const arr2d<T>&a,const arr2d<T>&b){arr2d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2;r.allocate(d1,d2);for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1)=a(i+1,j+1)!=b(i+1,j+1)?-1:0;return r;}

// ═══════════════════════════════════════════════════════════
//  arr3d<T>
// ═══════════════════════════════════════════════════════════

template<typename T>
struct arr3d {
    T* data=nullptr; f2c_integer ext1=0,ext2=0,ext3=0,lb1=1,lb2=1,lb3=1,s1=1,s2=0,s3=0; bool owns=false;
    arr3d()=default;
    arr3d(T* p,f2c_integer d1,f2c_integer d2,f2c_integer d3,f2c_integer l1=1,f2c_integer l2=1,f2c_integer l3=1):data(p),ext1(d1),ext2(d2),ext3(d3),lb1(l1),lb2(l2),lb3(l3),s1(1),s2(d1),s3(d1*d2),owns(false){}
    ~arr3d(){if(owns&&data)delete[] data;}
    arr3d(const arr3d&)=delete; arr3d& operator=(const arr3d&)=delete;
    arr3d(arr3d&&o)noexcept:data(o.data),ext1(o.ext1),ext2(o.ext2),ext3(o.ext3),lb1(o.lb1),lb2(o.lb2),lb3(o.lb3),s1(o.s1),s2(o.s2),s3(o.s3),owns(o.owns){o.data=nullptr;o.owns=false;}
    arr3d& operator=(arr3d&&o)noexcept{if(this!=&o){if(owns&&data)delete[] data;data=o.data;ext1=o.ext1;ext2=o.ext2;ext3=o.ext3;lb1=o.lb1;lb2=o.lb2;lb3=o.lb3;s1=o.s1;s2=o.s2;s3=o.s3;owns=o.owns;o.data=nullptr;o.owns=false;}return*this;}
    T& at(f2c_integer i,f2c_integer j,f2c_integer k){return data[(i-lb1)*s1+(j-lb2)*s2+(k-lb3)*s3];}
    const T& at(f2c_integer i,f2c_integer j,f2c_integer k)const{return data[(i-lb1)*s1+(j-lb2)*s2+(k-lb3)*s3];}
    T& operator()(f2c_integer i,f2c_integer j,f2c_integer k){return at(i,j,k);}
    const T& operator()(f2c_integer i,f2c_integer j,f2c_integer k)const{return at(i,j,k);}
    bool allocate(f2c_integer n1,f2c_integer n2,f2c_integer n3){if(owns&&data)delete[] data;size_t t=(size_t)n1*n2*n3;data=new(std::nothrow)T[t];if(!data){owns=false;return false;}ext1=n1;ext2=n2;ext3=n3;lb1=1;lb2=1;lb3=1;s1=1;s2=n1;s3=n1*n2;owns=true;if constexpr(std::is_scalar_v<T>)std::memset(data,0,t*sizeof(T));return true;}
    void deallocate(){if(owns&&data){delete[] data;data=nullptr;owns=false;}}
    f2c_integer size()const{return ext1*ext2*ext3;}
    f2c_integer size(f2c_integer d)const{return d==1?ext1:(d==2?ext2:ext3);}
    f2c_integer lbound(f2c_integer d)const{return d==1?lb1:(d==2?lb2:lb3);}
    f2c_integer ubound(f2c_integer d)const{if(d==1)return lb1+(ext1-1)*s1;if(d==2)return lb2+(ext2-1)*s2;return lb3+(ext3-1)*s3;}
    arr3d& operator+=(const arr3d& o){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++){if(k<o.ext1*o.ext2*o.ext3)data[k]+=o.data[k];}return*this;}
    arr3d& operator-=(const arr3d& o){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++){if(k<o.ext1*o.ext2*o.ext3)data[k]-=o.data[k];}return*this;}
    arr3d& operator*=(const arr3d& o){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++){if(k<o.ext1*o.ext2*o.ext3)data[k]*=o.data[k];}return*this;}
    arr3d& operator/=(const arr3d& o){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++){if(k<o.ext1*o.ext2*o.ext3)data[k]/=o.data[k];}return*this;}
    arr3d& operator+=(T s){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++)data[k]+=s;return*this;}
    arr3d& operator-=(T s){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++)data[k]-=s;return*this;}
    arr3d& operator*=(T s){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++)data[k]*=s;return*this;}
    arr3d& operator/=(T s){f2c_integer n=ext1*ext2*ext3;for(f2c_integer k=0;k<n;k++)data[k]/=s;return*this;}
};

template<typename T> arr3d<T> operator+(const arr3d<T>&a,const arr3d<T>&b){arr3d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)+b(i+1,j+1,k+1);return r;}
template<typename T> arr3d<T> operator-(const arr3d<T>&a,const arr3d<T>&b){arr3d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)-b(i+1,j+1,k+1);return r;}
template<typename T> arr3d<T> operator*(const arr3d<T>&a,const arr3d<T>&b){arr3d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)*b(i+1,j+1,k+1);return r;}
template<typename T> arr3d<T> operator/(const arr3d<T>&a,const arr3d<T>&b){arr3d<T>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)/b(i+1,j+1,k+1);return r;}
template<typename T> arr3d<T> operator-(const arr3d<T>&a){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=-a.data[k];return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator+(const arr3d<T>&a,S s){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=a.data[k]+static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator-(const arr3d<T>&a,S s){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=a.data[k]-static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator*(const arr3d<T>&a,S s){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=a.data[k]*static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator/(const arr3d<T>&a,S s){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=a.data[k]/static_cast<T>(s);return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator+(S s,const arr3d<T>&a){return a+static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator*(S s,const arr3d<T>&a){return a*static_cast<T>(s);}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator-(S s,const arr3d<T>&a){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=static_cast<T>(s)-a.data[k];return r;}
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0> arr3d<T> operator/(S s,const arr3d<T>&a){arr3d<T>r;r.allocate(a.ext1,a.ext2,a.ext3);f2c_integer n=a.ext1*a.ext2*a.ext3;for(f2c_integer k=0;k<n;k++)r.data[k]=static_cast<T>(s)/a.data[k];return r;}
template<typename T> arr3d<f2c_logical> operator>(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)>b(i+1,j+1,k+1)?-1:0;return r;}
template<typename T> arr3d<f2c_logical> operator<(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)<b(i+1,j+1,k+1)?-1:0;return r;}
template<typename T> arr3d<f2c_logical> operator>=(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)>=b(i+1,j+1,k+1)?-1:0;return r;}
template<typename T> arr3d<f2c_logical> operator<=(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)<=b(i+1,j+1,k+1)?-1:0;return r;}
template<typename T> arr3d<f2c_logical> operator==(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)==b(i+1,j+1,k+1)?-1:0;return r;}
template<typename T> arr3d<f2c_logical> operator!=(const arr3d<T>&a,const arr3d<T>&b){arr3d<f2c_logical>r;f2c_integer d1=a.ext1<b.ext1?a.ext1:b.ext1,d2=a.ext2<b.ext2?a.ext2:b.ext2,d3=a.ext3<b.ext3?a.ext3:b.ext3;r.allocate(d1,d2,d3);for(f2c_integer k=0;k<d3;k++)for(f2c_integer j=0;j<d2;j++)for(f2c_integer i=0;i<d1;i++)r(i+1,j+1,k+1)=a(i+1,j+1,k+1)!=b(i+1,j+1,k+1)?-1:0;return r;}

// ═══════════════════════════════════════════════════════════
//  Variadic recursive array assignment helpers
//  Replace temporary _f2c_tmp arrays with direct assignment
//  for cleaner generated code.
// ═══════════════════════════════════════════════════════════

// Contiguous assignment: assign values to consecutive elements
template<typename T, typename V>
inline void assign_vals(T* ptr, V val) {
    *ptr = static_cast<T>(val);
}
template<typename T, typename V, typename... Args>
inline void assign_vals(T* ptr, V val, Args... args) {
    *ptr = static_cast<T>(val);
    assign_vals(ptr + 1, args...);
}

// Strided assignment: assign values at regular intervals
// e.g., assign_strided(&m[0], 3, 1.0, 2.0) → m[0]=1.0, m[3]=2.0
template<typename T, typename V>
inline void assign_strided(T* ptr, f2c_integer stride, V val) {
    ptr[0] = static_cast<T>(val);
}
template<typename T, typename V, typename... Args>
inline void assign_strided(T* ptr, f2c_integer stride, V val, Args... args) {
    ptr[0] = static_cast<T>(val);
    assign_strided(ptr + stride, stride, args...);
}

} // namespace f2c
