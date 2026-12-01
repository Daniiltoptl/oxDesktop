#pragma once

#include <QtCore/QString>

#include <cstdint>

namespace Extera::Lastseen {

// Stores the last moment the client itself saw a peer online, per account.
// It is deliberately separate from the server last seen: the value is local,
// it is shown with a "locally observed" mark when the server hides the status.
[[nodiscard]] bool Enabled();
void SetEnabled(bool value);

// accountPath is Storage::Account::accountPath() of the peer's account.
void Observe(
	const QString &accountPath,
	quint64 peerId,
	int timestamp);
[[nodiscard]] int Observed(
	const QString &accountPath,
	quint64 peerId);

void Save(const QString &accountPath);

} // namespace Extera::Lastseen
