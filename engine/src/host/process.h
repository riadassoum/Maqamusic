// Child processes: the scanner's probes and the bridges.
#pragma once
#include <string>
#include <vector>

namespace mq::host {

std::string engineFor(int bits);  // path of the engine that hosts such plug-ins

// Runs "engine --probe path" and collects its lines: first the list of what is
// in the file, then for each plug-in whether it could be created and how it is
// tuned. Every line restarts the clock, with extraMs.
struct ProbeResult { std::vector<std::string> lines; bool timedOut = false, started = false; };
ProbeResult runProbe(const std::string& exe, const std::string& path, int timeoutMs, int extraMs);

void crashQuietly();
int bridgeMain(int argc, char** argv);

}  // namespace mq::host
