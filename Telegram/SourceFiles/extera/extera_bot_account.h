#pragma once

class PeerData;
class HistoryItem;

namespace MTP {
class Error;
} // namespace MTP

namespace Main {
class Session;
} // namespace Main

namespace Extera::BotAccount {

// Sessions signed in with a bot token (auth.importBotAuthorization).
// Bots cannot list dialogs, read history or search, so the client keeps
// its own cache of everything this session has seen: the raw messages,
// users and chats, in <account>/oxd_bot_cache.bin. Live updates and every
// answer from the server overwrite the cached copies.
//
// Bot message ids in private chats and basic groups come from one shared
// sequence, so older history is found by asking messages.getMessages for
// windows of ids below the newest known one (it works for bots); the scan
// position is kept, so each launch continues where the previous stopped.
[[nodiscard]] bool Is(not_null<const Main::Session*> session);

// Starts the cache for this session; safe to call repeatedly.
void Track(not_null<Main::Session*> session);

struct Dialogs {
	QVector<MTPMessage> messages;
	QVector<MTPDialog> dialogs;
	QVector<MTPUser> users;
	QVector<MTPChat> chats;
};

// The chat list. `done` fires once: from the cache when there is one (a
// fresh copy is then applied in the background), otherwise from the server.
void LoadDialogs(
	not_null<Main::Session*> session,
	Fn<void(Dialogs)> done);

// Dialog entries for chats that showed up while the client runs
// (messages.getPeerDialogs is not available to bots). `done` always fires.
void LoadDialogEntries(
	not_null<Main::Session*> session,
	std::vector<PeerId> peers,
	Fn<void(const MTPmessages_PeerDialogs &)> done);

// Bots get BOT_METHOD_INVALID from messages.getHistory, so a chat shows
// the newest messages known for it, fetched by id and scanned for when
// only a few are known. Returns 0 when nothing can be requested.
[[nodiscard]] mtpRequestId RequestHistory(
	not_null<PeerData*> peer,
	Fn<void(const MTPmessages_Messages &)> done,
	Fn<void(const MTP::Error &)> fail);

// Text search over the cached messages, newest first. `inPeer` limits it
// to one chat. Found messages are added to the session as existing ones.
[[nodiscard]] std::vector<not_null<HistoryItem*>> Search(
	not_null<Main::Session*> session,
	const QString &query,
	PeerData *inPeer,
	int limit);

// Hooks from Data::Session; they do nothing for user sessions.
void CacheMessage(not_null<Main::Session*> session, const MTPMessage &data);
void CacheUser(not_null<Main::Session*> session, const MTPUser &data);
void CacheChat(not_null<Main::Session*> session, const MTPChat &data);

} // namespace Extera::BotAccount
