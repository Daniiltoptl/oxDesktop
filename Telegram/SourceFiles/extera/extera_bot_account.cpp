#include "extera/extera_bot_account.h"

#include "apiwrap.h"
#include "base/timer.h"
#include "data/data_changes.h"
#include "data/data_channel.h"
#include "data/data_peer.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "history/history.h"
#include "history/history_item.h"
#include "main/main_session.h"
#include "storage/storage_account.h"

#include <QtCore/QFile>
#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSaveFile>

namespace Extera::BotAccount {
namespace {

constexpr auto kSaveDelay = 2 * crl::time(1000);
constexpr auto kMessagesPerRequest = 100;
constexpr auto kMaxRemembered = 5000;
constexpr auto kRecentPerChat = 100;

struct Remembered {
	MsgId lastId = 0;
	uint64 accessHash = 0; // Channels only.
	std::vector<MsgId> recent; // Sorted, at most kRecentPerChat.
};

class Tracker final {
public:
	explicit Tracker(not_null<Main::Session*> session);
	~Tracker();

	[[nodiscard]] const base::flat_map<PeerId, Remembered> &chats() const {
		return _chats;
	}

private:
	void load();
	void remember(not_null<PeerData*> peer, MsgId id);
	void save();

	const not_null<Main::Session*> _session;
	const QString _path;
	base::flat_map<PeerId, Remembered> _chats;
	base::Timer _saveTimer;
	rpl::lifetime _lifetime;

};

base::flat_map<not_null<Main::Session*>, Tracker*> &Trackers() {
	static auto result = base::flat_map<not_null<Main::Session*>, Tracker*>();
	return result;
}

Tracker::Tracker(not_null<Main::Session*> session)
: _session(session)
, _path(session->local().basePath() + u"oxd_bot_chats.json"_q)
, _saveTimer([=] { save(); }) {
	load();
	_session->data().newItemAdded(
	) | rpl::on_next([=](not_null<HistoryItem*> item) {
		remember(item->history()->peer, item->id);
	}, _lifetime);
	_session->data().itemIdChanged(
	) | rpl::on_next([=](const Data::Session::IdChange &change) {
		if (const auto peer = _session->data().peerLoaded(
				change.newId.peer)) {
			remember(peer, change.newId.msg);
		}
	}, _lifetime);
}

Tracker::~Tracker() {
	if (_saveTimer.isActive()) {
		save();
	}
}

void Tracker::load() {
	auto file = QFile(_path);
	if (!file.open(QIODevice::ReadOnly)) {
		return;
	}
	const auto list = QJsonDocument::fromJson(file.readAll()).array();
	for (const auto &value : list) {
		const auto object = value.toObject();
		const auto peer = DeserializePeerId(
			object.value(u"peer"_q).toString().toULongLong());
		const auto id = MsgId(object.value(u"msg"_q).toVariant().toLongLong());
		if (!peer || !IsServerMsgId(id)) {
			continue;
		}
		auto recent = std::vector<MsgId>();
		for (const auto &one : object.value(u"ids"_q).toArray()) {
			const auto value = MsgId(one.toVariant().toLongLong());
			if (IsServerMsgId(value)) {
				recent.push_back(value);
			}
		}
		ranges::sort(recent);
		recent.erase(ranges::unique(recent), end(recent));
		_chats[peer] = Remembered{
			.lastId = id,
			.accessHash = object.value(
				u"hash"_q).toString().toULongLong(),
			.recent = std::move(recent),
		};
	}
}

void Tracker::remember(not_null<PeerData*> peer, MsgId id) {
	if (!IsServerMsgId(id) || peer->isSelf()) {
		return;
	}
	auto &entry = _chats[peer->id];
	const auto i = ranges::lower_bound(entry.recent, id);
	if (i != end(entry.recent) && *i == id) {
		return;
	}
	entry.recent.insert(i, id);
	if (entry.recent.size() > kRecentPerChat) {
		entry.recent.erase(begin(entry.recent));
	}
	entry.lastId = std::max(entry.lastId, id);
	if (const auto channel = peer->asChannel()) {
		entry.accessHash = channel->accessHash();
	}
	if (_chats.size() > kMaxRemembered) {
		// Forget the chat that has been silent for the longest time.
		const auto oldest = ranges::min_element(
			_chats,
			std::less<>(),
			[](const auto &pair) { return pair.second.lastId.bare; });
		_chats.erase(oldest);
	}
	_saveTimer.callOnce(kSaveDelay);
}

void Tracker::save() {
	auto list = QJsonArray();
	for (const auto &[peer, entry] : _chats) {
		auto object = QJsonObject{
			{ u"peer"_q, QString::number(SerializePeerId(peer)) },
			{ u"msg"_q, QString::number(entry.lastId.bare) },
		};
		if (entry.accessHash) {
			object.insert(u"hash"_q, QString::number(entry.accessHash));
		}
		auto ids = QJsonArray();
		for (const auto id : entry.recent) {
			ids.push_back(double(id.bare));
		}
		object.insert(u"ids"_q, ids);
		list.push_back(object);
	}
	auto file = QSaveFile(_path);
	if (file.open(QIODevice::WriteOnly)) {
		file.write(QJsonDocument(list).toJson(QJsonDocument::Compact));
		file.commit();
	}
}

[[nodiscard]] MTPDialog MakeDialog(PeerId peer, MsgId top) {
	return MTP_dialog(
		MTP_flags(0),
		peerToMTP(peer),
		MTP_int(int(top.bare)),
		MTP_int(int(top.bare)), // read_inbox_max_id
		MTP_int(int(top.bare)), // read_outbox_max_id
		MTP_int(0), // unread_count
		MTP_int(0), // unread_mentions_count
		MTP_int(0), // unread_reactions_count
		MTP_int(0), // unread_poll_votes_count
		MTP_peerNotifySettings(
			MTP_flags(0),
			MTPBool(),
			MTPBool(),
			MTPint(),
			MTPNotificationSound(),
			MTPNotificationSound(),
			MTPNotificationSound(),
			MTPBool(),
			MTPBool(),
			MTPNotificationSound(),
			MTPNotificationSound(),
			MTPNotificationSound()),
		MTPint(), // pts
		MTPDraftMessage(),
		MTPint(), // folder_id
		MTPint()); // ttl_period
}

} // namespace

bool Is(not_null<const Main::Session*> session) {
	return session->user()->isBot();
}

void Track(not_null<Main::Session*> session) {
	if (!Is(session) || Trackers().contains(session)) {
		return;
	}
	const auto tracker = session->lifetime().make_state<Tracker>(session);
	Trackers().emplace(session, tracker);
	session->lifetime().add([=] {
		Trackers().remove(session);
	});
}

void LoadDialogs(
		not_null<Main::Session*> session,
		Fn<void(Dialogs)> done) {
	Track(session);
	const auto i = Trackers().find(session);
	if (i == end(Trackers()) || i->second->chats().empty()) {
		done({});
		return;
	}

	struct State {
		Dialogs result;
		int pending = 0;
		Fn<void(Dialogs)> done;
	};
	const auto state = std::make_shared<State>();
	state->done = std::move(done);

	const auto finishOne = [=] {
		if (--state->pending > 0) {
			return;
		}
		auto top = base::flat_map<PeerId, MsgId>();
		for (const auto &message : state->result.messages) {
			const auto peer = PeerFromMessage(message);
			const auto id = IdFromMessage(message);
			if (peer && IsServerMsgId(id)) {
				auto &known = top[peer];
				known = std::max(known, id);
			}
		}
		for (const auto &[peer, id] : top) {
			state->result.dialogs.push_back(MakeDialog(peer, id));
		}
		base::take(state->done)(base::take(state->result));
	};
	const auto append = [=](const MTPmessages_Messages &result) {
		result.match([](const MTPDmessages_messagesNotModified &) {
		}, [&](const auto &data) {
			auto &to = state->result;
			to.messages.append(data.vmessages().v);
			to.users.append(data.vusers().v);
			to.chats.append(data.vchats().v);
		});
	};
	const auto request = [=](auto &&mtpRequest) {
		++state->pending;
		session->api().request(
			std::move(mtpRequest)
		).done([=](const MTPmessages_Messages &result) {
			append(result);
			finishOne();
		}).fail([=] {
			finishOne();
		}).send();
	};

	// Guard against `done` firing before every request is counted.
	++state->pending;
	auto common = QVector<MTPInputMessage>();
	const auto flushCommon = [&] {
		if (!common.isEmpty()) {
			request(MTPmessages_GetMessages(
				MTP_vector<MTPInputMessage>(base::take(common))));
		}
	};
	for (const auto &[peer, entry] : i->second->chats()) {
		const auto id = MTP_inputMessageID(MTP_int(int(entry.lastId.bare)));
		if (peer.is<ChannelId>()) {
			request(MTPchannels_GetMessages(
				MTP_inputChannel(
					MTP_long(peerToChannel(peer).bare),
					MTP_long(entry.accessHash)),
				MTP_vector<MTPInputMessage>(1, id)));
		} else {
			common.push_back(id);
			if (common.size() >= kMessagesPerRequest) {
				flushCommon();
			}
		}
	}
	flushCommon();
	finishOne();
}

mtpRequestId RequestHistory(
		not_null<PeerData*> peer,
		Fn<void(const MTPmessages_Messages &)> done,
		Fn<void(const MTP::Error &)> fail) {
	const auto session = &peer->session();
	Track(session);
	const auto i = Trackers().find(session);
	if (i == end(Trackers())) {
		return 0;
	}
	const auto &chats = i->second->chats();
	const auto j = chats.find(peer->id);
	if (j == end(chats) || j->second.recent.empty()) {
		return 0;
	}
	auto ids = QVector<MTPInputMessage>();
	ids.reserve(int(j->second.recent.size()));
	for (const auto id : j->second.recent) {
		ids.push_back(MTP_inputMessageID(MTP_int(int(id.bare))));
	}
	// History answers list the newest message first.
	const auto normalize = [=](const MTPmessages_Messages &result) {
		auto messages = QVector<MTPMessage>();
		auto users = QVector<MTPUser>();
		auto chats = QVector<MTPChat>();
		result.match([](const MTPDmessages_messagesNotModified &) {
		}, [&](const auto &data) {
			for (const auto &message : data.vmessages().v) {
				if (message.type() != mtpc_messageEmpty) {
					messages.push_back(message);
				}
			}
			users = data.vusers().v;
			chats = data.vchats().v;
		});
		ranges::sort(messages, std::greater<>(), [](const MTPMessage &m) {
			return IdFromMessage(m).bare;
		});
		done(MTP_messages_messages(
			MTP_vector<MTPMessage>(std::move(messages)),
			MTP_vector<MTPForumTopic>(),
			MTP_vector<MTPChat>(std::move(chats)),
			MTP_vector<MTPUser>(std::move(users))));
	};
	if (const auto channel = peer->asChannel()) {
		return session->api().request(MTPchannels_GetMessages(
			channel->inputChannel(),
			MTP_vector<MTPInputMessage>(std::move(ids))
		)).done(normalize).fail(fail).send();
	}
	return session->api().request(MTPmessages_GetMessages(
		MTP_vector<MTPInputMessage>(std::move(ids))
	)).done(normalize).fail(fail).send();
}

} // namespace Extera::BotAccount
