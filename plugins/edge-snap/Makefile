CXX ?= c++
PKG_CONFIG ?= pkg-config
CPPFLAGS += $(shell $(PKG_CONFIG) --cflags hyprland pixman-1 libdrm xcb)
CXXFLAGS ?= -O2
CXXFLAGS += -std=c++26 -fPIC -Wall -Wno-unused-parameter
LDFLAGS += -shared
all: edge-snap.so
edge-snap.so: main.cpp preview-zone.hpp preview-animation.hpp preview-palette.hpp preview-palette-path.hpp edge-command.hpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(LDFLAGS) $< -o $@
.PHONY: all
