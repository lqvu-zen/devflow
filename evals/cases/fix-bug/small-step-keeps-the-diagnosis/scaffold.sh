#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit '**Needs** nothing.
**Done when** a regression test reproduces the crash' '**Needs** nothing.
**Size:** small
**Done when** a regression test reproduces the crash'
ci_state green
