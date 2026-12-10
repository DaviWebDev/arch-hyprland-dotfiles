CXX ?= c++
PKG_CONFIG ?= pkg-config
CPPFLAGS += $(shell $(PKG_CONFIG) --cflags hyprland pixman-1 libdrm xcb)
CXXFLAGS ?= -O2
CXXFLAGS += -std=c++26 -fPIC -Wall -Wno-unused-parameter
LDFLAGS += -shared
all: snap-layout-resize-sync.so
snap-layout-resize-sync.so: main.cpp split.hpp hud.hpp hud-palette.hpp lifecycle.hpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(LDFLAGS) $< -o $@
.PHONY: all
