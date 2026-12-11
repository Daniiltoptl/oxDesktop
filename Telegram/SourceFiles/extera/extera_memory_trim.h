#pragma once

namespace Extera::MemoryTrim {

// While the client sits in the background, give memory it does not touch
// back to the system: 60 s after deactivation and then every 10 minutes.
// Pages come back on demand when the window is used again.
void Start();

} // namespace Extera::MemoryTrim
