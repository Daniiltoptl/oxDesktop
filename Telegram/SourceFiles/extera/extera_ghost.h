#pragma once

#include "data/data_peer.h"
#include "extera/extera_config.h"

namespace Extera {

[[nodiscard]] inline bool HideReadFor(not_null<PeerData*> peer) {
	if (!Bool(u"ghost_mode"_q)) {
		return false;
	}
	if (peer->isChat() || peer->isMegagroup()) {
		return Bool(u"ghost_hide_read_groups"_q);
	} else if (peer->isChannel()) {
		return Bool(u"ghost_hide_read_channels"_q);
	} else if (peer->isUser()) {
		return Bool(u"ghost_hide_read_pms"_q);
	}
	return false;
}

} // namespace Extera
