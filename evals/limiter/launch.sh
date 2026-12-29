#!/usr/bin/env bash
set -euo pipefail
test "$$" -eq 1
g++ -dumpfullversion > compiler
for case in axis ramp; do
    for version in before after; do
        name="$case/$version"
        g++ -std=c++17 -O1 -I"$name" -D"${case^^}" probe.cpp -o "$name/probe"
        "$name/probe" < "$case/input" > "$name/values"
        for suite in before after; do
            # Quoted includes search the test's own directory before -I. Keep it header-free.
            cp "$case/$suite/rate_limiter.cpp" test.cpp
            g++ -std=c++17 -I"$name" -I/usr/src/googletest/googlemock/include -MMD -MF deps \
                test.cpp -lgtest_main -lgtest -pthread -o "$name/check"
            grep -Fq "$name/control_toolbox/rate_limiter.hpp" deps
            rc=0
            "$name/check" --gtest_output="xml:$name/$suite.xml" || rc=$?
            if ((rc>1)); then exit "$rc"; fi
            echo "$rc" > "$name/$suite.exit"
        done
    done
done
