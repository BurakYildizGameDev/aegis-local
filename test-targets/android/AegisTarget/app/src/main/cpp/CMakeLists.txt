cmake_minimum_required(VERSION 3.22.1)
project(aegisnative CXX)

# T04: NativeActivity girdisi "boom" ise abort() → SIGABRT tombstone (STAB-CRASH-002).
add_library(aegisnative SHARED aegisnative.cpp)
find_library(log-lib log)
target_link_libraries(aegisnative ${log-lib})
