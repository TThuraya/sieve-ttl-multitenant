# Builds our standalone tools into bin/. libCacheSim (with our algorithms) is built by setup.sh.
CXX ?= c++
CXXFLAGS ?= -O2 -std=c++17
TOOLS = ttlsim mtsim make_bench_trace convert_twitter make_xcheck_trace conc_bench

all: $(addprefix bin/,$(TOOLS))

bin/%: src/%.cpp src/trace.h | bin
	$(CXX) $(CXXFLAGS) -o $@ $<

bin/mtsim: src/mtsim.cpp src/ttlsim.cpp src/trace.h | bin
	$(CXX) $(CXXFLAGS) -o $@ src/mtsim.cpp

bin/conc_bench: src/conc_bench.cpp | bin
	$(CXX) $(CXXFLAGS) -pthread -o $@ $<

bin:
	mkdir -p bin

clean:
	rm -rf bin

.PHONY: all clean
