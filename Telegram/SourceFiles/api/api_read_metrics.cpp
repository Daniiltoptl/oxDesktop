/*
This file is part of Telegram Desktop,
the official desktop application for the Telegram messaging service.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "api/api_read_metrics.h"

#include "apiwrap.h"
#include "data/data_peer.h"

namespace Api {
namespace {

constexpr auto kSendTimeout = crl::time(5000);
constexpr auto kMaxWait = crl::time(3600 * 1000);
constexpr auto kMaxPerRequest = 100;

} // namespace

ReadMetrics::ReadMetrics(not_null<ApiWrap*> api)
: _api(&api->instance())
, _timer([=] { send(); }) {
}

void ReadMetrics::add(
		not_null<PeerData*> peer,
		FinalizedReadMetric metric) {
	_pending[peer].push_back(metric);
	if (!_timer.isActive()) {
		_timer.callOnce(kSendTimeout);
	}
}

void ReadMetrics::send() {
	if (const auto wait = _floodUntil - crl::now(); wait > 0) {
		_timer.callOnce(std::min(wait, kMaxWait));
		return;
	}
	for (auto i = _pending.begin(); i != _pending.end();) {
		if (_requests.contains(i->first)) {
			++i;
			continue;
		}

		auto &pending = i->second;
		const auto count = std::min(int(pending.size()), kMaxPerRequest);
		auto batch = std::vector<FinalizedReadMetric>(
			pending.begin(),
			pending.begin() + count);
		auto metrics = QVector<MTPInputMessageReadMetric>();
		metrics.reserve(count);
		for (const auto &m : batch) {
			metrics.push_back(MTP_inputMessageReadMetric(
				MTP_int(m.msgId.bare),
				MTP_long(m.viewId),
				MTP_int(m.timeInViewMs),
				MTP_int(m.activeTimeInViewMs),
				MTP_int(m.heightToViewportRatioPermille),
				MTP_int(m.seenRangeRatioPermille)));
		}
		pending.erase(pending.begin(), pending.begin() + count);
		const auto peer = i->first;
		if (pending.empty()) {
			i = _pending.erase(i);
		} else {
			++i;
		}
		const auto finish = [=] {
			_requests.erase(peer);
			if (!_pending.empty() && !_timer.isActive()) {
				_timer.callOnce(kSendTimeout);
			}
		};
		const auto requestId = _api.request(MTPmessages_ReportReadMetrics(
			peer->input(),
			MTP_vector<MTPInputMessageReadMetric>(std::move(metrics))
		)).done([=](const MTPBool &) {
			finish();
		}).fail([=](const MTP::Error &error) {
			if (MTP::IsFloodError(error)) {
				_requests.erase(peer);
				auto &queued = _pending[peer];
				queued.insert(queued.begin(), batch.begin(), batch.end());
				const auto &type = error.type();
				const auto seconds = std::max(
					type.mid(type.lastIndexOf('_') + 1).toInt(),
					0);
				_floodUntil = std::max(
					_floodUntil,
					crl::now() + seconds * crl::time(1000));
				const auto delay = std::max(
					std::min(_floodUntil - crl::now(), kMaxWait),
					crl::time(0));
				_timer.callOnce(delay);
				return;
			}
			finish();
		}).send();

		_requests.emplace(peer, requestId);
	}
}

} // namespace Api
