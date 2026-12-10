CXX ?= c++
PKG_CONFIG ?= pkg-config
CPPFLAGS += $(shell $(PKG_CONFIG) --cflags hyprland pixman-1 libdrm xcb)
CXXFLAGS ?= -O2
CXXFLAGS += -std=c++26 -fPIC -Wall -Wno-unused-parameter
LDFLAGS += -shared

all: csd-state-bridge.so

csd-state-bridge.so: main.cpp bridge-command.hpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(LDFLAGS) $< -o $@

.PHONY: all
