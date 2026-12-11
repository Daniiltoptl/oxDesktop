#include "extera/extera_box_buttons.h"
#include "extera/extera_plugins_ui.h"

#include "apiwrap.h"
#include "api/api_common.h"
#include "boxes/sticker_set_box.h"
#include "data/data_document.h"
#include "data/data_document_media.h"
#include "data/data_file_origin.h"
#include "data/data_session.h"
#include "data/stickers/data_custom_emoji.h"
#include "data/stickers/data_stickers.h"
#include "data/stickers/data_stickers_set.h"
#include "main/main_session.h"
#include "base/flat_set.h"
#include "ui/widgets/shadow.h"
#include "ui/image/image.h"
#include "ui/text/text_entity.h"
#include "core/application.h"
#include "styles/style_chat_helpers.h"
#include "styles/style_boxes.h"
#include "ui/chat/attach/attach_prepare.h"
#include "api/api_common.h"
#include "window/window_peer_menu.h"
#include "storage/storage_media_prepare.h"
#include "storage/localimageloader.h"
#include "ui/effects/animations.h"
#include "core/ui_integration.h"
#include "core/file_utilities.h"
#include "extera/extera_plugin_install_review.h"
#include "extera/extera_plugins.h"
#include "ui/painter.h"
#include "extera/extera_config.h"
#include "history/history.h"
#include "history/history_item.h"
#include "lang/lang_keys.h"
#include "settings/settings_common.h"
#include "ui/boxes/confirm_box.h"
#include "ui/boxes/single_choice_box.h"
#include "ui/layers/generic_box.h"
#include "ui/vertical_list.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/continuous_sliders.h"
#include "ui/widgets/fields/input_field.h"
#include "ui/text/text_utilities.h"
#include "ui/widgets/labels.h"
#include "ui/widgets/popup_menu.h"
#include "ui/wrap/vertical_layout.h"
#include "window/window_session_controller.h"
#include "extera/extera_plugin_trust.h"
#include "boxes/translate_box.h"
#include "data/data_user.h"
#include "ui/wrap/slide_wrap.h"
#include "extera/extera_config.h"
#include "base/timer.h"
#include "base/call_delayed.h"
#include "core/click_handler_types.h"
#include <QtWidgets/QTextEdit>
#include <QtCore/QRegularExpression>
#include "ui/effects/animations.h"
#include "ui/boxes/confirm_box.h"
#include "styles/style_layers.h"
#include "styles/style_menu_icons.h"
#include "styles/style_settings.h"

#include <QtCore/QJsonArray>
#include <QtCore/QFile>
#include <QtCore/QStringList>
#include <QtGui/QGuiApplication>
#include <QtGui/QClipboard>
#include <QtGui/QCursor>
#include <QtSvg/QSvgRenderer>
#include <QtGui/QPainterPath>
#include <QtCore/QFileInfo>
#include <QtCore/QJsonObject>
#include <QtCore/QJsonValue>
#include <QtCore/QTimer>
#include <memory>

namespace Extera::Plugins {

void ShowPluginSettingsPage(
	not_null<Window::SessionController*> controller,
	const QString &id,
	const QString &page,
	const QString &title);

namespace {

enum class ThreatLevel {
	Danger,
	Attention,
	Other,
};

struct Threat {
	QString key;
	ThreatLevel level = ThreatLevel::Other;
	const style::icon *icon = nullptr;
	const style::icon *chip = nullptr;
	QString chipText;
	QString title;
	QString about;
};

[[nodiscard]] std::vector<Threat> CollectThreats(
	const QJsonObject &capabilities);

void ShowThreatsBox(
	not_null<Window::SessionController*> controller,
	const QString &path,
	std::vector<Threat> threats);

void StartPluginPort(
	not_null<Window::SessionController*> controller,
	const QString &path);

void ShowPluginError(
	not_null<Window::SessionController*> controller,
	const QString &name,
	const QString &error,
	const QString &unsupportedMethods = QString());

[[nodiscard]] QString Subtitle(const QJsonObject &info) {
	auto parts = QStringList();
	const auto version = info.value(u"version"_q).toString();
	const auto author = info.value(u"author"_q).toString();
	if (!version.isEmpty()) {
		parts.push_back(u"v"_q + version);
	}
	if (!author.isEmpty()) {
		parts.push_back(author);
	}
	return parts.join(QString::fromUtf8(" \xE2\x80\xA2 "));
}

[[nodiscard]] QString PluginIconValue(const QJsonValue &value) {
	if (value.isString()) {
		return value.toString().trimmed();
	}
	// Custom emoji document ids are often supplied as JSON integers. Preserve
	// the full id instead of silently turning it into an empty QString.
	const auto documentId = value.toInteger(-1);
	return (documentId > 0) ? QString::number(documentId) : QString();
}

void ShowInput(
		not_null<Window::SessionController*> controller,
		const QString &title,
		const QString &value,
		bool multiline,
		Fn<void(QString)> done) {
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setTitle(rpl::single(title));
		const auto field = box->addRow(object_ptr<Ui::InputField>(
			box,
			multiline
				? st::defaultInputField
				: st::defaultInputField,
			multiline
				? Ui::InputField::Mode::MultiLine
				: Ui::InputField::Mode::SingleLine,
			rpl::single(QString()),
			value));
		box->setFocusCallback([=] { field->setFocusFast(); });
		const auto submit = [=] {
			done(field->getLastText().trimmed());
			box->closeBox();
		};
		field->submits() | rpl::on_next(submit, field->lifetime());
		box->addButton(tr::lng_settings_save(), submit);
		box->addButton(tr::lng_cancel(), [=] { box->closeBox(); });
	}));
}

void AskForPortAnswer(
		not_null<Window::SessionController*> controller,
		QJsonObject prepared,
		QString prompt,
		QString copiedMessage) {
	QGuiApplication::clipboard()->setText(prompt);
	controller->showToast(copiedMessage);
	ShowInput(
		controller,
		tr::lng_oxd_plugin_port_answer(tr::now),
		QString(),
		true,
		[=](QString answer) {
			const auto result = Call(u"port_check"_q, QJsonObject{
				{ u"prepared"_q, prepared },
				{ u"answer"_q, answer },
			}).toObject();
			const auto errors = result.value(u"errors"_q).toArray();
			if (!errors.isEmpty()) {
				const auto fix = result.value(u"fix"_q).toString();
				if (fix.isEmpty()) {
					controller->showToast(
						tr::lng_oxd_plugin_port_invalid(tr::now));
					return;
				}
				const auto weak = base::make_weak(controller);
				QTimer::singleShot(0, [=] {
					if (const auto strong = weak.get()) {
						AskForPortAnswer(
							strong,
							prepared,
							fix,
							tr::lng_oxd_plugin_port_fix_copied(tr::now));
					}
				});
				return;
			}
			const auto code = result.value(u"code"_q).toString();
			if (code.isEmpty()) {
				controller->showToast(tr::lng_oxd_plugin_port_invalid(tr::now));
				return;
			}
			const auto path = Call(u"port_save"_q, QJsonObject{
				{ u"prepared"_q, prepared },
				{ u"code"_q, code },
			}).toString();
			if (path.isEmpty()) {
				controller->showToast(
					tr::lng_extera_plugins_install_failed(tr::now));
				return;
			}
			controller->showToast(tr::lng_oxd_plugin_port_saved(tr::now));
			File::ShowInFolder(path);
		});
}

void StartPluginPort(
		not_null<Window::SessionController*> controller,
		const QString &path) {
	const auto prepared = Call(u"port_prepare"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	const auto system = prepared.value(u"system"_q).toString();
	const auto user = prepared.value(u"user"_q).toString();
	if (system.isEmpty() || user.isEmpty()) {
		controller->showToast(tr::lng_extera_plugins_bad_file(tr::now));
		return;
	}
	AskForPortAnswer(
		controller,
		prepared,
		system + u"\n\n"_q + user,
		tr::lng_oxd_plugin_port_prompt_copied(tr::now));
}

// page is empty for the plugin's own settings, or a path such as "/3/1"
// for a subpage a row opens through create_sub_fragment.
void FillSettings(
		not_null<Ui::VerticalLayout*> container,
		not_null<Window::SessionController*> controller,
		const QString &id,
		const QString &page = QString()) {
	const auto request = [=](QJsonObject args) {
		args.insert(u"id"_q, id);
		if (!page.isEmpty()) {
			args.insert(u"page"_q, page);
		}
		return args;
	};
	const auto items = Call(u"settings"_q, request({})).toArray();
	if (items.isEmpty()) {
		auto enabled = false;
		for (const auto &entry : Call(u"list"_q).toArray()) {
			const auto info = entry.toObject();
			if (info.value(u"id"_q).toString() == id) {
				enabled = info.value(u"enabled"_q).toBool();
			}
		}
		Ui::AddSkip(container);
		container->add(
			object_ptr<Ui::FlatLabel>(
				container,
				(enabled
					? tr::lng_oxd_plugin_no_settings()
					: tr::lng_oxd_plugin_settings_off()),
				st::exteraAbout),
			st::exteraAboutPadding);
		return;
	}
	const auto changed = [=](int index, QJsonValue value) {
		Call(u"setting_changed"_q, request({
			{ u"index"_q, index },
			{ u"value"_q, value },
		}));
	};
	Ui::AddSkip(container);
	for (const auto &entry : items) {
		const auto item = entry.toObject();
		const auto kind = item.value(u"kind"_q).toString();
		const auto index = item.value(u"index"_q).toInt();
		const auto text = item.value(u"text"_q).toString();
		const auto subtext = item.value(u"subtext"_q).toString();
		if (kind == u"unsupported"_q) {
			const auto api = item.value(u"api"_q).toString();
			const auto warning = container->add(
				object_ptr<Ui::LinkButton>(
					container,
					tr::lng_oxd_plugin_unsupported_title(tr::now)),
				st::exteraPluginSubtextPadding);
			warning->setClickedCallback([=] {
				ShowPluginError(
					controller,
					id,
					tr::lng_oxd_plugin_unsupported(tr::now),
					api);
			});
			if (!text.isEmpty()) {
				container->add(
					object_ptr<Ui::FlatLabel>(
						container,
						rpl::single(text),
						st::exteraSubtitle),
					st::exteraPluginSubtextPadding);
			}
		} else if (kind == u"header"_q) {
			Ui::AddSkip(container);
			Ui::AddSubsectionTitle(container, rpl::single(text));
		} else if (kind == u"divider"_q) {
			if (text.isEmpty()) {
				// A thin separator, as on Android; the wide section divider
				// looked like a broken grey bar inside the settings box.
				Ui::AddSkip(container, st::settingsCheckboxesSkip);
				container->add(object_ptr<Ui::PlainShadow>(container));
				Ui::AddSkip(container, st::settingsCheckboxesSkip);
			} else {
				Ui::AddDividerText(container, rpl::single(text));
			}
		} else if (kind == u"switch"_q) {
			const auto button = container->add(
				object_ptr<Ui::SettingsButton>(
					container,
					rpl::single(text),
					st::settingsButtonNoIcon));
			button->toggleOn(rpl::single(item.value(u"value"_q).toBool()));
			button->toggledChanges(
			) | rpl::on_next([=](bool value) {
				changed(index, value);
			}, button->lifetime());
			if (!subtext.isEmpty()) {
				container->add(
					object_ptr<Ui::FlatLabel>(
						container,
						rpl::single(subtext),
						st::exteraSubtitle),
					st::exteraPluginSubtextPadding);
			}
		} else if (kind == u"selector"_q) {
			auto options = std::vector<QString>();
			for (const auto &option : item.value(u"items"_q).toArray()) {
				options.push_back(option.toString());
			}
			const auto current = std::make_shared<rpl::variable<int>>(
				item.value(u"value"_q).toInt());
			const auto label = current->value(
			) | rpl::map([=](int value) {
				return (value >= 0 && value < int(options.size()))
					? options[value]
					: QString();
			});
			const auto button = Settings::AddButtonWithLabel(
				container,
				rpl::single(text),
				label,
				st::settingsButtonNoIcon);
			button->setClickedCallback([=] {
				controller->show(Box([=](not_null<Ui::GenericBox*> box) {
					SingleChoiceBox(box, {
						.title = rpl::single(text),
						.options = options,
						.initialSelection = current->current(),
						.callback = [=](int value) {
							*current = value;
							changed(index, value);
						},
					});
				}));
			});
		} else if (kind == u"input"_q || kind == u"edit_text"_q) {
			const auto title = (kind == u"edit_text"_q)
				? item.value(u"hint"_q).toString()
				: text;
			const auto current = std::make_shared<rpl::variable<QString>>(
				item.value(u"value"_q).toString());
			const auto secret = item.value(u"key"_q).toString().contains(
				u"key"_q,
				Qt::CaseInsensitive);
			const auto label = current->value(
			) | rpl::map([=](const QString &value) {
				return (secret && !value.isEmpty())
					? QString(std::min(int(value.size()), 12), QChar(0x2022))
					: value.left(40);
			});
			const auto button = Settings::AddButtonWithLabel(
				container,
				rpl::single(title),
				label,
				st::settingsButtonNoIcon);
			const auto multiline = item.value(u"multiline"_q).toBool();
			button->setClickedCallback([=] {
				ShowInput(controller, title, current->current(), multiline, [=](
						QString value) {
					*current = value;
					changed(index, value);
				});
			});
			if (!subtext.isEmpty()) {
				container->add(
					object_ptr<Ui::FlatLabel>(
						container,
						rpl::single(subtext),
						st::exteraSubtitle),
					st::exteraPluginSubtextPadding);
			}
		} else if (kind == u"slider"_q) {
			const auto min = item.value(u"min"_q).toDouble();
			const auto max = item.value(u"max"_q).toDouble();
			const auto step = std::max(
				item.value(u"step"_q).toDouble(),
				0.001);
			if (max > min) {
				const auto count = std::clamp(
					int(std::round((max - min) / step)) + 1,
					2,
					2000);
				auto values = std::vector<float>();
				values.reserve(count);
				for (auto i = 0; i != count; ++i) {
					values.push_back(float(min + i * step));
				}
				values.back() = float(max);
				auto current = item.value(u"value"_q).toDouble();
				if (current < min || current > max) {
					current = item.value(u"default"_q).toDouble();
				}
				auto index = 0;
				for (auto i = 0; i != int(values.size()); ++i) {
					if (std::abs(values[i] - current)
						< std::abs(values[index] - current)) {
						index = i;
					}
				}
				const auto format = [=](float value) {
					const auto rounded = int(std::round(value));
					return (std::abs(value - rounded) < 0.001f)
						? QString::number(rounded)
						: QString::number(value, 'f', 1);
				};
				container->add(
					object_ptr<Ui::FlatLabel>(
						container,
						rpl::single(text),
						st::exteraSubtitle),
					st::exteraPluginSubtextPadding);
				auto sliderWithLabel = Settings::MakeSliderWithLabel(
					container,
					st::settingsScale,
					st::settingsScaleLabel,
					st::normalFont->spacew * 2,
					st::settingsScaleLabel.style.font->width(QString(15, '0')),
					true);
				container->add(
					std::move(sliderWithLabel.widget),
					st::settingsBigScalePadding);
				const auto slider = sliderWithLabel.slider;
				const auto label = sliderWithLabel.label;
				label->setText(format(values[index]));
				slider->setPseudoDiscrete(
					int(values.size()),
					[=](int i) { return values[std::clamp(
						i, 0, int(values.size()) - 1)]; },
					values[index],
					[=](float value) { label->setText(format(value)); },
					[=](float value) {
						label->setText(format(value));
						changed(index, value);
					});
			}
		} else if (kind == u"text"_q) {
			const auto red = item.value(u"red"_q).toBool();
			const auto accent = item.value(u"accent"_q).toBool();
			const auto button = container->add(
				object_ptr<Ui::SettingsButton>(
					container,
					rpl::single(text),
					red
						? st::settingsAttentionButton
						: accent
						? st::settingsButtonLightNoIcon
						: st::settingsButtonNoIcon));
			if (item.value(u"clickable"_q).toBool()) {
				button->setClickedCallback([=] {
					const auto result = Call(u"setting_click"_q, request({
						{ u"index"_q, index },
					})).toObject();
					const auto subpage = result.value(u"page"_q).toString();
					if (!subpage.isEmpty()) {
						ShowPluginSettingsPage(controller, id, subpage, text);
					}
				});
			} else if (item.value(u"button"_q).toBool()) {
				button->setDisabled(true);
			} else {
				button->setAttribute(Qt::WA_TransparentForMouseEvents);
			}
			if (!subtext.isEmpty()) {
				container->add(
					object_ptr<Ui::FlatLabel>(
						container,
						rpl::single(subtext),
						st::exteraSubtitle),
					st::exteraPluginSubtextPadding);
			}
		}
	}
	Ui::AddSkip(container);
}

[[maybe_unused]] void FillPermissions(
		not_null<Ui::VerticalLayout*> container,
		not_null<Window::SessionController*> controller,
		const QString &id) {
	Ui::AddSkip(container);
	container->add(
		object_ptr<Ui::FlatLabel>(
			container,
			tr::lng_oxd_plugin_perm_none(),
			st::exteraAbout),
		st::exteraAboutPadding);
}

[[nodiscard]] QStringList PinnedPlugins() {
	return String(u"plugins_pinned"_q).split(',', Qt::SkipEmptyParts);
}

void SetPluginPinned(const QString &id, bool pinned) {
	auto list = PinnedPlugins();
	list.removeAll(id);
	if (pinned) {
		list.push_front(id);
	}
	Config::Instance().setString(u"plugins_pinned"_q, list.join(','));
}

void SharePluginFile(
		not_null<Window::SessionController*> controller,
		const QString &path) {
	if (path.isEmpty() || !QFile::exists(path)) {
		controller->showToast(tr::lng_extera_plugins_bad_file(tr::now));
		return;
	}
	const auto session = &controller->session();
	Window::ShowChooseRecipientBox(controller, [=](
			not_null<Data::Thread*> thread) {
		auto list = Storage::PrepareMediaList(
			QStringList{ path },
			st::sendMediaPreviewSize,
			session->premium());
		if (list.error != Ui::PreparedList::Error::None
			|| list.files.empty()) {
			controller->showToast(tr::lng_extera_plugins_bad_file(tr::now));
			return true;
		}
		session->api().sendFiles(
			std::move(list),
			SendMediaType::File,
			nullptr,
			Api::SendAction(thread));
		controller->showToast(tr::lng_extera_plugins_shared(tr::now));
		return true;
	});
}

void SendPluginApiRequest(
		not_null<Window::SessionController*> controller,
		const QString &name,
		const QString &unsupportedMethods) {
	const auto session = &controller->session();
	const auto payload = u"/pl_query\nPlugin: "_q
		+ name.left(128)
		+ u"\nUnsupported APIs:\n"_q
		+ unsupportedMethods.left(3000);
	const auto weak = base::make_weak(controller);
	const auto send = [=](PeerData *peer) {
		const auto strong = weak.get();
		if (!strong) {
			return;
		}
		if (!peer) {
			strong->showToast(tr::lng_oxd_plugin_request_failed(tr::now));
			return;
		}
		const auto bot = peer->asUser();
		if (!bot || !bot->isBot()) {
			strong->showToast(tr::lng_oxd_plugin_request_failed(tr::now));
			return;
		}
		const auto history = session->data().history(peer);
		auto message = Api::MessageToSend(Api::SendAction(history));
		message.textWithTags = TextWithTags{ payload, {} };
		session->api().sendMessage(std::move(message));
		strong->showPeerHistory(peer);
		strong->showToast(tr::lng_oxd_plugin_request_sent(tr::now));
	};
	if (const auto peer = session->data().peerByUsername(u"oxsup_bot"_q)) {
		send(peer);
		return;
	}
	session->api().request(MTPcontacts_ResolveUsername(
		MTP_flags(0),
		MTP_string(u"oxsup_bot"_q),
		MTP_string()
	)).done([=](const MTPcontacts_ResolvedPeer &result) {
		session->data().processUsers(result.data().vusers());
		session->data().processChats(result.data().vchats());
		const auto peer = session->data().peerLoaded(
			peerFromMTP(result.data().vpeer()));
		if (peer) {
			send(peer);
		} else if (const auto strong = weak.get()) {
			strong->showToast(tr::lng_oxd_plugin_request_failed(tr::now));
		}
	}).fail([=] {
		if (const auto strong = weak.get()) {
			strong->showToast(tr::lng_oxd_plugin_request_failed(tr::now));
		}
	}).send();
}

void ShowPluginError(
		not_null<Window::SessionController*> controller,
		const QString &name,
		const QString &error,
		const QString &unsupportedMethods) {
	auto text = error;
	if (!unsupportedMethods.isEmpty()) {
		// Some callers pass only the heading; always list the calls.
		const auto methods = unsupportedMethods.split(
			'\n',
			Qt::SkipEmptyParts);
		if (!methods.isEmpty() && !text.contains(methods.front())) {
			text += u"\n\n\u2022 "_q + methods.join(u"\n\u2022 "_q);
		}
	}
	const auto log = text.left(128 * 1024);
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setTitle(rpl::single(name));
		box->setWidth(st::exteraPluginCodeWidth);
		const auto label = box->addRow(
			object_ptr<Ui::FlatLabel>(box, st::exteraPluginCode));
		label->setText(log);
		label->setSelectable(true);
		box->addButton(tr::lng_extera_plugins_copy_code(), [=] {
			QGuiApplication::clipboard()->setText(log);
			controller->showToast(tr::lng_text_copied(tr::now));
		});
		if (!unsupportedMethods.isEmpty()) {
			// A full-width button: three actions did not fit the footer.
			const auto request = box->addRow(
				object_ptr<Ui::RoundButton>(
					box,
					tr::lng_oxd_plugin_request_button(),
					st::exteraInstallButton),
				st::exteraInstallButtonMargin);
			request->setFullRadius(true);
			request->setTextTransform(
				Ui::RoundButtonTextTransform::NoTransform);
			box->widthValue() | rpl::on_next([=](int width) {
				const auto margin = st::exteraInstallButtonMargin;
				request->setFullWidth(
					width - margin.left() - margin.right());
			}, request->lifetime());
			request->setClickedCallback([=] {
				box->closeBox();
				const auto weak = base::make_weak(controller);
				base::call_delayed(crl::time(500), [=] {
					if (const auto strong = weak.get()) {
						SendPluginApiRequest(
							strong,
							name,
							unsupportedMethods);
					}
				});
			});
		}
		box->addButton(tr::lng_close(), [=] { box->closeBox(); });
	}));
}

[[nodiscard]] QString LocalizedPluginError(const QString &error) {
	if (error == u"OBFUSCATED"_q) {
		return tr::lng_oxd_plugin_danger_text(tr::now);
	}
	if (error == u"UNKNOWN_SOURCE"_q) {
		return tr::lng_oxd_plugin_unknown_blocked(tr::now);
	}
	if (error.startsWith(u"CRITICAL_SECURITY_THREAT"_q)) {
		return tr::lng_oxd_plugin_critical_threat(tr::now)
			+ u"\n\n"_q
			+ error.mid(u"CRITICAL_SECURITY_THREAT"_q.size()).trimmed();
	}
	if (error == u"OXD_PLUGIN_SAFE_MODE"_q
		|| error == u"Installed, but plugins cannot run while safe mode is enabled."_q) {
		return tr::lng_oxd_safe_mode_blocked(tr::now);
	}
	const auto requirementsCode = u"OXD_PLUGIN_REQUIREMENTS_FAILED:"_q;
	const auto legacyRequirementsPrefix = u"Requirements installation failed:"_q;
	if (error.startsWith(requirementsCode)) {
		return tr::lng_oxd_plugin_requirements_failed(tr::now)
			+ error.mid(requirementsCode.size());
	} else if (error.startsWith(legacyRequirementsPrefix)) {
		return tr::lng_oxd_plugin_requirements_failed(tr::now)
			+ error.mid(legacyRequirementsPrefix.size());
	}
	const auto crashCode = u"OXD_PLUGIN_CRASHED:"_q;
	if (error.startsWith(crashCode)) {
		const auto detailsStart = error.indexOf(u"\n"_q, crashCode.size());
		if (detailsStart > 0) {
			return tr::lng_oxd_plugin_crashed(tr::now)
				+ error.mid(detailsStart);
		}
		return tr::lng_oxd_plugin_crashed(tr::now);
	}
	const auto crashPrefix = u"Plugin disabled after a crash in "_q;
	if (error.startsWith(crashPrefix)) {
		const auto detailsStart = error.indexOf(u":\n"_q, crashPrefix.size());
		if (detailsStart > 0) {
			return tr::lng_oxd_plugin_crashed(tr::now)
				+ error.mid(detailsStart + 1);
		}
		return tr::lng_oxd_plugin_crashed(tr::now) + u"\n"_q + error;
	}
	return error;
}

[[nodiscard]] QString PluginErrorLabel(const QString &error) {
	if (error == u"OBFUSCATED"_q
		|| error.startsWith(u"CRITICAL_SECURITY_THREAT"_q)) {
		return tr::lng_oxd_plugin_danger_title(tr::now);
	}
	if (error == u"UNKNOWN_SOURCE"_q) {
		return tr::lng_extera_plugins_unknown(tr::now);
	}
	if (error == u"OXD_PLUGIN_SAFE_MODE"_q
		|| error == u"Installed, but plugins cannot run while safe mode is enabled."_q) {
		return tr::lng_extera_plugins_safe(tr::now);
	}
	if (error.startsWith(u"OXD_PLUGIN_REQUIREMENTS_FAILED:"_q)
		|| error.startsWith(u"Requirements installation failed:"_q)) {
		return tr::lng_extera_plugins_install_failed(tr::now);
	}
	if (error.startsWith(u"OXD_PLUGIN_CRASHED:"_q)
		|| error.startsWith(u"Plugin disabled after a crash in "_q)) {
		return tr::lng_oxd_plugin_crashed(tr::now);
	}
	return error.trimmed().split('\n').last();
}

constexpr auto kPuzzleSvg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><path fill='#ffffff' d='M20.5 11H19V7c0-1.1-.9-2-2-2h-4V3.5C13 2.12 11.88 1 10.5 1S8 2.12 8 3.5V5H4c-1.1 0-1.99.9-1.99 2v3.8H3.5c1.49 0 2.7 1.21 2.7 2.7s-1.21 2.7-2.7 2.7H2V20c0 1.1.9 2 2 2h3.8v-1.5c0-1.49 1.21-2.7 2.7-2.7 1.49 0 2.7 1.21 2.7 2.7V22H17c1.1 0 2-.9 2-2v-4h1.5c1.38 0 2.5-1.12 2.5-2.5S21.88 11 20.5 11z'/></svg>";

[[nodiscard]] QImage PuzzleImage(int size, QColor color) {
	const auto ratio = style::DevicePixelRatio();
	auto result = QImage(
		QSize(size, size) * ratio,
		QImage::Format_ARGB32_Premultiplied);
	result.fill(Qt::transparent);
	{
		auto p = QPainter(&result);
		QSvgRenderer(QByteArray(kPuzzleSvg)).render(
			&p,
			QRectF(0, 0, size * ratio, size * ratio));
	}
	result = style::colorizeImage(result, color);
	result.setDevicePixelRatio(ratio);
	return result;
}

[[nodiscard]] TextWithEntities WithLinks(const QString &text) {
	return TextUtilities::ParseEntities(
		text,
		TextParseLinks | TextParseMentions | TextParseHashtags);
}

void SetupLinks(
		not_null<Ui::FlatLabel*> label,
		not_null<Ui::GenericBox*> box) {
	label->setClickHandlerFilter([=](const ClickHandlerPtr &, Qt::MouseButton) {
		box->closeBox();
		return true;
	});
}

void SetupPluginIcon(
		not_null<Ui::AbstractButton*> widget,
		not_null<Window::SessionController*> controller,
		const QString &icon,
		int size,
		int badge) {
	struct State {
		std::shared_ptr<Data::DocumentMedia> media;
		StickerSetIdentifier set;
		Data::StickersType type = Data::StickersType::Stickers;
		QImage image;
		QImage puzzle;
		Ui::Animations::Simple appear;
		bool failed = false;
	};
	widget->resize(size, size + badge / 3);
	const auto state = widget->lifetime().make_state<State>();
	const auto slash = icon.lastIndexOf('/');
	const auto emojiId = icon.toLongLong();
	const auto directEmoji = slash < 0 && emojiId > 0;
	state->failed = (slash <= 0 && !directEmoji);
	const auto ready = [=] {
		if (!state->image.isNull() || !state->media) {
			return;
		}
		// Animated custom emoji never produce getStickerLarge(). Use their
		// downloaded sticker thumbnail (or inline preview) for the plugin icon.
		auto image = state->media->getStickerLarge();
		if (!image) {
			image = state->media->getStickerSmall();
		}
		if (!image) {
			image = state->media->thumbnailInline();
		}
		if (!image) {
			return;
		}
		const auto ratio = style::DevicePixelRatio();
		state->image = image->original().scaled(
			QSize(size, size) * ratio,
			Qt::KeepAspectRatio,
			Qt::SmoothTransformation);
		state->image.setDevicePixelRatio(ratio);
		state->appear.start(
			[=] { widget->update(); },
			0.,
			1.,
			st::exteraInstallIconDuration,
			anim::easeOutCirc);
	};
	widget->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(widget);
		auto hq = PainterHighQualityEnabler(p);
		const auto left = (widget->width() - size) / 2;
		const auto rect = QRect(left, 0, size, size);
		const auto radius = st::exteraInstallIconRadius;
		p.setPen(Qt::NoPen);
		if (state->failed && state->image.isNull()) {
			p.setBrush(st::windowBgActive);
			p.drawRoundedRect(rect, radius, radius);
			st::exteraIconPlugins.paintInCenter(
				p,
				rect,
				st::windowFgActive->c);
		} else {
			const auto shown = state->image.isNull()
				? 0.
				: state->appear.value(1.);
			if (shown < 1.) {
				p.setOpacity(1. - shown);
				p.setBrush(st::windowBgOver);
				p.drawRoundedRect(rect, radius, radius);
				p.setOpacity(1.);
			}
			if (shown > 0.) {
				const auto real = state->image.size()
					/ state->image.devicePixelRatio();
				const auto scale = 0.85 + 0.15 * shown;
				p.setOpacity(shown);
				p.translate(rect.center());
				p.scale(scale, scale);
				const auto iconSize = std::max(size, int(st::exteraInstallIcon));
				if (real.width() != iconSize && real.width() > 0) {
					p.scale(iconSize / float64(real.width()), iconSize / float64(real.height()));
				}
				p.drawImage(
					QPoint(-real.width() / 2, -real.height() / 2),
					state->image);
				p.resetTransform();
				p.setOpacity(1.);
			}
		}
		if (badge > 0) {
			const auto circle = QRect(
				rect.x() + rect.width() - badge * 2 / 3,
				rect.y() + rect.height() - badge * 2 / 3,
				badge,
				badge);
			p.setBrush(st::boxBg);
			p.drawEllipse(circle);
			const auto stroke = st::exteraInstallBadgeStroke;
			const auto inner = circle.marginsRemoved(
				{ stroke, stroke, stroke, stroke });
			p.setBrush(st::windowSubTextFg);
			p.drawEllipse(inner);
			const auto glyph = st::exteraInstallBadgeGlyph;
			if (state->puzzle.isNull()) {
				state->puzzle = PuzzleImage(glyph, st::boxBg->c);
			}
			p.drawImage(
				QPoint(
					inner.x() + (inner.width() - glyph) / 2,
					inner.y() + (inner.height() - glyph) / 2),
				state->puzzle);
		}
	}, widget->lifetime());
	widget->setClickedCallback([=] {
		if (state->set.shortName.isEmpty() && !state->set.id) {
			return;
		}
		controller->show(Box<StickerSetBox>(
			controller->uiShow(),
			state->set,
			state->type));
	});

	if (state->failed) {
		return;
	}
	if (directEmoji) {
		const auto session = &controller->session();
		const auto weak = base::make_weak(widget);
		session->data().customEmojiManager().resolve(DocumentId(emojiId))
		| rpl::on_next_error([=](not_null<DocumentData*> document) {
			if (!weak) {
				return;
			}
			if (const auto sticker = document->sticker()) {
				state->set = sticker->set;
				state->type = sticker->setType;
			}
			state->media = document->createMediaView();
			state->media->checkStickerLarge();
			state->media->checkStickerSmall();
			state->media->goodThumbnailWanted();
			if (!state->media->loaded()) {
				document->save(document->stickerOrGifOrigin(), QString());
			}
			ready();
			session->downloaderTaskFinished(
			) | rpl::filter([=] {
				return state->image.isNull();
			}) | rpl::on_next([=] {
				state->media->checkStickerLarge();
				state->media->checkStickerSmall();
				state->media->goodThumbnailWanted();
				ready();
			}, widget->lifetime());
		}, [=](rpl::empty_error) {
			if (weak) {
				state->failed = true;
				widget->update();
			}
		}, widget->lifetime());
		return;
	}
	const auto name = icon.left(slash);
	const auto index = icon.mid(slash + 1).toInt();
	const auto session = &controller->session();
	const auto weak = base::make_weak(widget);
	session->api().request(MTPmessages_GetStickerSet(
		MTP_inputStickerSetShortName(MTP_string(name)),
		MTP_int(0)
	)).done([=](const MTPmessages_StickerSet &result) {
		if (!weak) {
			return;
		}
		result.match([&](const MTPDmessages_stickerSet &data) {
			const auto set = session->data().stickers().feedSetFull(data);
			state->set = set->identifier();
			state->type = set->type();
			if (index < 0 || index >= set->stickers.size()) {
				state->failed = true;
				widget->update();
				return;
			}
			const auto document = set->stickers[index];
			state->media = document->createMediaView();
			state->media->checkStickerLarge();
			state->media->checkStickerSmall();
			if (!state->media->loaded()) {
				document->save(document->stickerOrGifOrigin(), QString());
			}
			ready();
			session->downloaderTaskFinished(
			) | rpl::filter([=] {
				return state->image.isNull();
			}) | rpl::on_next([=] {
				state->media->checkStickerLarge();
				state->media->checkStickerSmall();
				ready();
			}, widget->lifetime());
		}, [&](const MTPDmessages_stickerSetNotModified &) {
			state->failed = true;
			widget->update();
		});
	}).fail([=] {
		if (weak) {
			state->failed = true;
			widget->update();
		}
	}).send();
}

void AddInstallIcon(
		not_null<Ui::GenericBox*> box,
		not_null<Window::SessionController*> controller,
		const QString &icon) {
	const auto widget = box->addRow(
		object_ptr<Ui::AbstractButton>(box),
		st::exteraInstallIconPadding);
	SetupPluginIcon(
		widget,
		controller,
		icon,
		st::exteraInstallIcon,
		st::exteraInstallBadge);
}

} // namespace

// MD3 expressive: the description starts folded into a tonal pill and
// unfolds below it, so long descriptions no longer stretch every card.
static void AddFoldedDescription(
		not_null<Ui::VerticalLayout*> card,
		const QString &id,
		const QString &description) {
	static auto expandedIds = base::flat_set<QString>();
	struct State {
		Ui::Animations::Simple arrow;
		bool shown = false;
	};
	const auto toggle = card->add(
		object_ptr<Ui::AbstractButton>(card),
		st::exteraPluginDescriptionPadding);
	const auto state = toggle->lifetime().make_state<State>();
	state->shown = expandedIds.contains(id);
	const auto font = st::semiboldFont;
	toggle->resize(toggle->width(), font->height + 2 * st::lineWidth * 8);
	const auto title = tr::lng_info_about_label(tr::now);

	const auto wrap = card->add(
		object_ptr<Ui::SlideWrap<Ui::VerticalLayout>>(
			card,
			object_ptr<Ui::VerticalLayout>(card)),
		st::exteraPluginDescriptionPadding);
	const auto inner = wrap->entity();
	inner->add(
		object_ptr<Ui::FlatLabel>(
			inner,
			rpl::single(description),
			st::boxLabel),
		style::margins(14, 10, 14, 12));
	inner->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(inner);
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBg);
		p.drawRoundedRect(inner->rect(), 16, 16);
	}, inner->lifetime());
	wrap->toggle(state->shown, anim::type::instant);

	toggle->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(toggle);
		auto hq = PainterHighQualityEnabler(p);
		const auto rect = toggle->rect();
		const auto radius = rect.height() / 2.;
		auto bg = st::windowBgActive->c;
		bg.setAlpha(toggle->isOver() ? 46 : 30);
		p.setPen(Qt::NoPen);
		p.setBrush(bg);
		p.drawRoundedRect(rect, radius, radius);

		p.setFont(font);
		p.setPen(st::windowActiveTextFg);
		const auto left = int(radius);
		p.drawText(
			rect.marginsRemoved({ left, 0, left, 0 }),
			title,
			style::al_left);

		// Chevron turns from "down" to "up" while the text unfolds.
		const auto progress = state->arrow.value(state->shown ? 1. : 0.);
		const auto size = font->height / 3.;
		const auto center = QPointF(
			rect.width() - radius - size,
			rect.height() / 2.);
		p.save();
		p.translate(center);
		p.rotate(180. * progress);
		auto pen = QPen(st::windowActiveTextFg->c, style::ConvertScaleExact(1.6));
		pen.setCapStyle(Qt::RoundCap);
		pen.setJoinStyle(Qt::RoundJoin);
		p.setPen(pen);
		p.setBrush(Qt::NoBrush);
		auto path = QPainterPath();
		path.moveTo(-size, -size / 2.);
		path.lineTo(0, size / 2.);
		path.lineTo(size, -size / 2.);
		p.drawPath(path);
		p.restore();
	}, toggle->lifetime());

	toggle->setClickedCallback([=] {
		state->shown = !state->shown;
		if (state->shown) {
			expandedIds.emplace(id);
		} else {
			expandedIds.remove(id);
		}
		state->arrow.start(
			[=] { toggle->update(); },
			state->shown ? 0. : 1.,
			state->shown ? 1. : 0.,
			st::slideWrapDuration);
		wrap->toggle(state->shown, anim::type::normal);
	});
}

void ShowPluginSettingsPage(
		not_null<Window::SessionController*> controller,
		const QString &id,
		const QString &page,
		const QString &pageTitle) {
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		auto title = pageTitle;
		if (title.isEmpty()) {
			title = id;
			for (const auto &entry : Call(u"list"_q).toArray()) {
				const auto info = entry.toObject();
				if (info.value(u"id"_q).toString() == id) {
					title = info.value(u"name"_q).toString();
				}
			}
		}
		box->setTitle(rpl::single(title));
		box->setWidth(st::boxWideWidth);
		const auto content = box->verticalLayout();
		const auto list = content->add(
			object_ptr<Ui::VerticalLayout>(content));
		FillSettings(list, controller, id, page);
		settingsChanges(
		) | rpl::filter([=](const QString &changed) {
			return changed == id;
		}) | rpl::on_next([=] {
			list->clear();
			FillSettings(list, controller, id, page);
			list->resizeToWidth(content->width());
		}, box->lifetime());
		box->addButton(tr::lng_close(), [=] { box->closeBox(); });
	}), Ui::LayerOption::KeepOther);
}

void ShowPluginSettings(
		not_null<Window::SessionController*> controller,
		const QString &id) {
	ShowPluginSettingsPage(controller, id, QString(), QString());
}

void FillPluginsList(
		not_null<Ui::VerticalLayout*> container,
		not_null<Window::SessionController*> controller) {
	const auto fillGeneration = std::make_shared<int>(0);
	const auto fill = [=] {
		const auto generation = ++*fillGeneration;
		// Keep the width before clearing rows: removing the last row can cause
		// the containing settings section to recompute its natural width.
		const auto availableWidth = container->width();
		container->clear();
		auto list = Call(u"list"_q).toArray().toVariantList();
		const auto pinned = PinnedPlugins();
		const auto sortMode = std::clamp(
			Extera::Config::Instance().intValue(u"plugins_sort_mode"_q),
			0,
			2);
		std::stable_sort(list.begin(), list.end(), [&](
				const QVariant &a,
				const QVariant &b) {
			const auto infoA = a.toMap();
			const auto infoB = b.toMap();
			if (sortMode == 1) {
				const auto comparison = QString::localeAwareCompare(
					infoA.value(u"name"_q).toString(),
					infoB.value(u"name"_q).toString());
				return (comparison == 0)
					? (infoA.value(u"id"_q).toString()
						< infoB.value(u"id"_q).toString())
					: (comparison < 0);
			}
			if (sortMode == 2) {
				return infoA.value(u"enabled"_q).toBool()
					&& !infoB.value(u"enabled"_q).toBool();
			}
			const auto indexA = pinned.indexOf(
				infoA.value(u"id"_q).toString());
			const auto indexB = pinned.indexOf(
				infoB.value(u"id"_q).toString());
			return (indexA >= 0)
				&& ((indexB < 0) || (indexA < indexB));
		});
		if (list.size() >= 3) {
			const auto options = std::vector<QString>{
				tr::lng_oxd_plugins_sort_pinned(tr::now),
				tr::lng_oxd_plugins_sort_name(tr::now),
				tr::lng_oxd_plugins_sort_enabled(tr::now),
			};
			const auto currentLabel = Extera::Config::Instance().intChanges(
				u"plugins_sort_mode"_q
			) | rpl::map([=](int value) {
				return options[std::clamp(value, 0, int(options.size()) - 1)];
			});
			const auto sortButton = Settings::AddButtonWithLabel(
				container,
				tr::lng_oxd_plugins_sort(),
				currentLabel,
				st::settingsButtonNoIcon);
			sortButton->setClickedCallback([=] {
				controller->show(Box([=](not_null<Ui::GenericBox*> box) {
					SingleChoiceBox(box, {
						.title = tr::lng_oxd_plugins_sort(),
						.options = options,
						.initialSelection = sortMode,
						.callback = [](int value) {
							Extera::Config::Instance().setInt(
								u"plugins_sort_mode"_q,
								std::clamp(value, 0, 2));
						},
					});
				}));
			});
			Ui::AddSkip(container, st::exteraPluginCardSkip);
		}
		if (list.isEmpty()) {
			container->add(
				object_ptr<Ui::FlatLabel>(
					container,
					tr::lng_extera_plugins_empty(),
					st::exteraAbout),
				st::exteraAboutPadding);
		}
		const auto firstCardRow = container->count();
		const auto cardOrder = std::make_shared<QStringList>();
		for (const auto &entry : list) {
			const auto info = QJsonObject::fromVariantMap(entry.toMap());
			const auto id = info.value(u"id"_q).toString();
			cardOrder->push_back(id);
			const auto active = info.value(u"enabled"_q).toBool()
				&& !Extera::Bool(u"plugins_safe_mode"_q);
			// The card and its trailing gap share one outer row. Reordering a
			// plugin therefore cannot strand a separate spacer between cards.
			const auto cardBlock = container->add(
				object_ptr<Ui::VerticalLayout>(container));
			const auto card = cardBlock->add(
				object_ptr<Ui::VerticalLayout>(cardBlock),
				st::exteraPluginCardMargin);
			card->paintRequest() | rpl::on_next([=] {
				auto p = QPainter(card);
				auto hq = PainterHighQualityEnabler(p);
				p.setPen(Qt::NoPen);
				p.setBrush(st::windowBgOver);
				p.drawRoundedRect(
					card->rect(),
					st::exteraPluginCardRadius,
					st::exteraPluginCardRadius);
				auto outline = st::windowBgRipple->c;
				outline.setAlpha(72);
				p.setBrush(Qt::NoBrush);
				p.setPen(QPen(outline, style::ConvertScaleExact(1.)));
				p.drawRoundedRect(
					QRectF(card->rect()).adjusted(.5, .5, -.5, -.5),
					st::exteraPluginCardRadius,
					st::exteraPluginCardRadius);
				if (active) {
					auto accent = st::windowActiveTextFg->c;
					accent.setAlpha(190);
					p.setPen(Qt::NoPen);
					p.setBrush(accent);
					p.drawRoundedRect(
						QRectF(1, 12, 3, card->height() - 24),
						1.5,
						1.5);
				}
			}, card->lifetime());
			Ui::AddSkip(card, st::exteraPluginCardSkip);
			const auto button = card->add(
				object_ptr<Ui::SettingsButton>(
					card,
					rpl::single(info.value(u"name"_q).toString()),
					st::exteraPluginNameButton));
			const auto iconSize = st::exteraPluginIcon;
			const auto iconLeft = st::settingsButtonNoIcon.padding.left();
			const auto shift = iconSize + st::exteraPluginIconSkip;
			auto namePadding = st::settingsButtonNoIcon.padding;
			namePadding.setLeft(namePadding.left() + shift);
			button->setPaddingOverride(namePadding);
			const auto toggled = button->lifetime().make_state<
				rpl::variable<bool>>(info.value(u"enabled"_q).toBool()
					&& !Extera::Bool(u"plugins_safe_mode"_q));
			button->toggleOn(toggled->value());
			button->toggledChanges(
			) | rpl::on_next([=](bool enabled) {
				if (enabled && Extera::Bool(u"plugins_safe_mode"_q)) {
					controller->showToast(
						tr::lng_oxd_safe_mode_blocked(tr::now));
					crl::on_main(button, [=] {
						toggled->force_assign(false);
					});
					return;
				}
				Call(u"set_enabled"_q, QJsonObject{
					{ u"id"_q, id },
					{ u"enabled"_q, enabled },
				});
			}, button->lifetime());
			const auto meta = card->add(
				object_ptr<Ui::FlatLabel>(
					card,
					rpl::single(Subtitle(info)),
					st::exteraSubtitle),
				st::exteraPluginMetaPadding + style::margins(shift, 0, 0, 0));
			const auto pluginPath = info.value(u"path"_q).toString();
			const auto code = card->add(
				object_ptr<Ui::LinkButton>(
					card,
					tr::lng_oxd_plugin_view_code(tr::now)),
				st::exteraPluginMetaPadding + style::margins(shift, 0, 0, 0),
				style::al_left);
			code->setClickedCallback([=] {
				ShowSourceBox(controller, pluginPath);
			});
			const auto icon = Ui::CreateChild<Ui::AbstractButton>(card);
			SetupPluginIcon(
				icon,
				controller,
				PluginIconValue(info.value(u"icon"_q)),
				iconSize,
				0);
			rpl::combine(
				button->geometryValue(),
				meta->geometryValue()
			) | rpl::on_next([=](QRect name, QRect line) {
				const auto top = name.y();
				const auto bottom = line.y() + line.height();
				icon->moveToLeft(
					iconLeft,
					top + (bottom - top - iconSize) / 2);
				icon->raise();
			}, icon->lifetime());
			const auto description = info.value(u"description"_q).toString();
			if (!description.isEmpty() && !Bool(u"plugins_compact_view"_q)) {
				if (Extera::Bool(u"material_design"_q)) {
					AddFoldedDescription(card, id, description);
				} else {
					card->add(
						object_ptr<Ui::FlatLabel>(
							card,
							rpl::single(description),
							st::boxLabel),
						st::exteraPluginDescriptionPadding);
				}
			}
			const auto rawError = info.value(u"error"_q).toString();
			const auto error = LocalizedPluginError(rawError);
			const auto name = info.value(u"name"_q).toString();
			if (!error.isEmpty()) {
				const auto errorLink = card->add(
					object_ptr<Ui::LinkButton>(
						card,
						PluginErrorLabel(rawError)),
					st::exteraPluginDescriptionPadding);
				errorLink->setClickedCallback([=] {
					ShowPluginError(controller, name, error);
				});
			}
			const auto unsupported = info.value(u"unsupported"_q).toArray();
			if (!unsupported.isEmpty()) {
				auto details = QStringList();
				for (const auto &entry : unsupported) {
					const auto method = entry.toString().trimmed();
					if (!method.isEmpty()) {
						details.push_back(method);
					}
				}
				if (!details.isEmpty()) {
					const auto methods = details.join(u"\n"_q);
					const auto text = tr::lng_oxd_plugin_unsupported(
						tr::now) + u"\n\n• "_q + details.join(u"\n• "_q);
					const auto warning = card->add(
						object_ptr<Ui::LinkButton>(
							card,
							tr::lng_oxd_plugin_unsupported_title(tr::now)),
						st::exteraPluginDescriptionPadding);
					warning->setClickedCallback([=] {
						ShowPluginError(controller, name, text, methods);
					});
				}
			}
			{
				// Whether the plugin actually runs in the OS sandbox. Ordinary
				// plugins are eligible only when automatic isolation is enabled
				// and the platform worker gate has passed its runtime checks.
				const auto isolation = info.value(u"isolation"_q).toString();
				const auto isolated = (isolation == u"compat"_q)
					|| (isolation == u"worker"_q);
				auto reasons = QStringList();
				for (const auto &entry : info.value(u"isolation_reasons"_q).toArray()) {
					const auto reason = entry.toString().trimmed();
					if (!reason.isEmpty()) {
						reasons.push_back(reason);
					}
				}
				const auto enabled = info.value(u"enabled"_q).toBool();
				if (isolated || enabled) {
					const auto status = card->add(
						object_ptr<Ui::LinkButton>(
							card,
							(isolated
								? tr::lng_oxd_plugin_isolated(tr::now)
								: tr::lng_oxd_plugin_not_isolated(tr::now))),
						st::exteraPluginDescriptionPadding);
					const auto about = isolated
						? tr::lng_oxd_plugin_isolated_about(tr::now)
						: (tr::lng_oxd_plugin_not_isolated_about(tr::now)
							+ (reasons.isEmpty()
								? QString()
								: (u"\n\n\u2022 "_q
									+ reasons.join(u"\n\u2022 "_q))));
					status->setClickedCallback([=] {
						ShowPluginError(controller, name, about);
					});
				}
			}
			const auto path = info.value(u"path"_q).toString();
			const auto actions = card->add(
				object_ptr<Ui::FixedHeightWidget>(
					card,
					st::exteraPluginAction.height),
				st::exteraPluginActionsPadding);
			auto buttons = std::vector<not_null<Ui::IconButton*>>();
			const auto addAction = [&](
					const style::icon &icon,
					Fn<void()> callback) {
				const auto button = Ui::CreateChild<Ui::IconButton>(
					actions,
					st::exteraPluginAction);
				button->setIconOverride(&icon, &icon);
				button->setClickedCallback(std::move(callback));
				buttons.push_back(button);
				return button;
			};
			addAction(st::menuIconSettings, [=] {
				ShowPluginSettings(controller, id);
			});
			const auto pinState = button->lifetime().make_state<bool>(
				pinned.contains(id));
			const auto pinButton = Ui::CreateChild<Ui::IconButton>(
				actions,
				st::exteraPluginAction);
			const auto setPinIcon = [=](bool isPinned) {
				const auto icon = isPinned
					? &st::menuIconUnpin
					: &st::menuIconPin;
				pinButton->setIconOverride(icon, icon);
			};
			setPinIcon(*pinState);
			pinButton->setClickedCallback([=] {
				const auto isPinned = !*pinState;
				*pinState = isPinned;
				SetPluginPinned(id, isPinned);
				setPinIcon(isPinned);
				if (sortMode != 0) {
					return;
				}
				// Reorder existing card rows instead of rebuilding the whole list
				// from inside an action. This keeps every card's controls alive.
				QTimer::singleShot(0, container.get(), [=] {
					// A queued pin update can outlive the card list if another
					// plugin change rebuilds it first. Never apply old row indices
					// to the replacement widgets.
					if (*fillGeneration != generation
						|| container->count()
							!= firstCardRow + cardOrder->size()) {
						return;
					}
					auto reordered = *cardOrder;
					const auto currentPinned = PinnedPlugins();
					std::stable_sort(
						reordered.begin(),
						reordered.end(),
						[&](const QString &a, const QString &b) {
							const auto indexA = currentPinned.indexOf(a);
							const auto indexB = currentPinned.indexOf(b);
							return (indexA >= 0)
								&& ((indexB < 0)
									|| (indexA < indexB));
						});
					const auto oldPosition = cardOrder->indexOf(id);
					const auto newPosition = reordered.indexOf(id);
					if (oldPosition >= 0
						&& newPosition >= 0
						&& oldPosition != newPosition) {
						container->reorderRows(
							firstCardRow + oldPosition,
							firstCardRow + newPosition);
						*cardOrder = std::move(reordered);
					}
				});
			});
			buttons.push_back(pinButton);
			const auto developer = Bool(u"plugins_developer_mode"_q);
			const auto menu = card->lifetime().make_state<
				base::unique_qptr<Ui::PopupMenu>>();
			const auto more = Ui::CreateChild<Ui::IconButton>(
				actions,
				st::exteraPluginAction);
			more->setIconOverride(&st::exteraIconMore, &st::exteraIconMore);
			more->setClickedCallback([=] {
				*menu = base::make_unique_q<Ui::PopupMenu>(
					more,
					st::popupMenuWithIcons);
				const auto raw = menu->get();
				raw->addAction(tr::lng_oxd_plugin_share(tr::now), [=] {
					SharePluginFile(controller, path);
				}, &st::menuIconShare);
				raw->addAction(tr::lng_oxd_plugin_show_file(tr::now), [=] {
					if (QFileInfo::exists(path)) {
						File::ShowInFolder(path);
					} else {
						controller->showToast(tr::lng_oxd_plugin_code_empty(tr::now));
					}
				}, &st::menuIconShowInFolder);
				raw->addAction(tr::lng_oxd_guard_run(tr::now), [=] {
					ShowThreatsBox(
						controller,
						path,
						CollectThreats(info.value(u"capabilities"_q).toObject()));
				}, &st::menuIconAntispam);
				raw->addAction(tr::lng_oxd_plugin_port(tr::now), [=] {
					StartPluginPort(controller, path);
				}, &st::menuIconTranslate);
				if (developer) {
					raw->addAction(tr::lng_oxd_plugin_reload(tr::now), [=] {
						crl::on_main(controller, [=] {
							const auto updated = Call(
								u"reload"_q,
								QJsonObject{ { u"id"_q, id } }).toObject();
							if (updated.contains(u"enabled"_q)) {
								toggled->force_assign(
									updated.value(u"enabled"_q).toBool()
									&& !Extera::Bool(
										u"plugins_safe_mode"_q));
							}
							controller->showToast(tr::lng_oxd_plugin_reloaded(
								tr::now,
								lt_name,
								name));
						});
					}, &st::menuIconRestore);
				}
				raw->popup(QCursor::pos());
			});
			const auto remove = Ui::CreateChild<Ui::IconButton>(
				actions,
				st::exteraPluginAction);
			remove->setIconOverride(
				&st::menuIconDeleteAttention,
				&st::menuIconDeleteAttention);
			remove->setClickedCallback([=] {
				controller->show(Ui::MakeConfirmBox({
					.text = tr::lng_extera_plugins_delete_sure(),
					.confirmed = [=](Fn<void()> close) {
						Call(u"delete"_q, QJsonObject{ { u"id"_q, id } });
						SetPluginPinned(id, false);
						notifyListChanged();
						close();
					},
					.confirmText = tr::lng_extera_plugins_delete(),
					.confirmStyle = &st::attentionBoxButton,
				}));
			});
			actions->widthValue() | rpl::on_next([=](int width) {
				auto left = 0;
				for (const auto &button : buttons) {
					button->moveToLeft(left, 0, width);
					left += button->width();
				}
				remove->moveToRight(0, 0, width);
				more->moveToRight(remove->width(), 0, width);
			}, actions->lifetime());
			cardBlock->add(object_ptr<Ui::FixedHeightWidget>(
				cardBlock,
				st::exteraPluginCardSkip));
		}
		container->showChildren();
		container->resizeToWidth(availableWidth);
	};
	fill();
	const auto refreshQueued = std::make_shared<bool>(false);
	const auto scheduleFill = [=] {
		if (*refreshQueued) {
			return;
		}
		*refreshQueued = true;
		QTimer::singleShot(0, container.get(), [=] {
			*refreshQueued = false;
			fill();
		});
	};
	listChanges(
	) | rpl::on_next(scheduleFill, container->lifetime());
	Extera::Config::Instance().intChanges(u"plugins_sort_mode"_q
	) | rpl::skip(1) | rpl::on_next([=](int) {
		// Rebuild after the choice dialog closes so widgets are not deleted
		// from inside the selection callback.
		scheduleFill();
	}, container->lifetime());
	Extera::Config::Instance().boolChanges(u"plugins_safe_mode"_q
	) | rpl::skip(1) | rpl::on_next([=](bool) {
		scheduleFill();
	}, container->lifetime());
}

namespace {

// Threats

enum class Chevron {
	None,
	Right,
	Down,
	Up,
};

[[nodiscard]] QColor ThreatColor(ThreatLevel level) {
	switch (level) {
	case ThreatLevel::Danger: return st::historyPeer1UserpicBg->c;
	case ThreatLevel::Attention: return st::historyPeer3UserpicBg->c;
	case ThreatLevel::Other: break;
	}
	return st::windowSubTextFg->c;
}

[[nodiscard]] std::vector<Threat> CollectThreats(
		const QJsonObject &capabilities) {
	auto result = std::vector<Threat>();
	const auto add = [&](
			const QString &key,
			ThreatLevel level,
			const style::icon &icon,
			const style::icon &chip,
			QString chipText,
			QString title,
			QString about) {
		if (capabilities.contains(key)) {
			result.push_back({
				.key = key,
				.level = level,
				.icon = &icon,
				.chip = &chip,
				.chipText = std::move(chipText),
				.title = std::move(title),
				.about = std::move(about),
			});
		}
	};
	using Level = ThreatLevel;
	add(
		u"native"_q,
		Level::Danger,
		st::exteraThreatCode,
		st::exteraChipCode,
		tr::lng_oxd_threat_chip_code(tr::now),
		tr::lng_oxd_threat_native(tr::now),
		tr::lng_oxd_threat_native_about(tr::now));
	add(
		u"hooks"_q,
		Level::Attention,
		st::exteraThreatCode,
		st::exteraChipCode,
		tr::lng_oxd_threat_chip_code(tr::now),
		tr::lng_oxd_threat_hooks(tr::now),
		tr::lng_oxd_threat_hooks_about(tr::now));
	add(
		u"files"_q,
		Level::Attention,
		st::exteraThreatFile,
		st::exteraChipFile,
		tr::lng_oxd_threat_chip_files(tr::now),
		tr::lng_oxd_threat_files(tr::now),
		tr::lng_oxd_threat_files_about(tr::now));
	add(
		u"network"_q,
		Level::Attention,
		st::exteraThreatGlobe,
		st::exteraChipGlobe,
		tr::lng_oxd_threat_chip_network(tr::now),
		tr::lng_oxd_threat_network(tr::now),
		tr::lng_oxd_threat_network_about(tr::now));
	add(
		u"messages.send"_q,
		Level::Attention,
		st::exteraThreatChat,
		st::exteraChipChat,
		tr::lng_oxd_threat_chip_messages(tr::now),
		tr::lng_oxd_threat_send(tr::now),
		tr::lng_oxd_threat_send_about(tr::now));
	add(
		u"messages.read"_q,
		Level::Other,
		st::exteraThreatChat,
		st::exteraChipChat,
		tr::lng_oxd_threat_chip_messages(tr::now),
		tr::lng_oxd_threat_read(tr::now),
		tr::lng_oxd_threat_read_about(tr::now));
	add(
		u"intents"_q,
		Level::Other,
		st::exteraThreatLink,
		st::exteraChipLink,
		tr::lng_oxd_threat_chip_links(tr::now),
		tr::lng_oxd_threat_intents(tr::now),
		tr::lng_oxd_threat_intents_about(tr::now));
	add(
		u"settings"_q,
		Level::Other,
		st::exteraThreatTune,
		st::exteraChipTune,
		tr::lng_oxd_threat_chip_settings(tr::now),
		tr::lng_oxd_threat_settings(tr::now),
		tr::lng_oxd_threat_settings_about(tr::now));
	add(
		u"dex"_q,
		Level::Other,
		st::exteraThreatCode,
		st::exteraChipCode,
		tr::lng_oxd_threat_chip_code(tr::now),
		tr::lng_oxd_threat_dex(tr::now),
		tr::lng_oxd_threat_dex_about(tr::now));
	return result;
}

void PaintTile(
		QPainter &p,
		QRect rect,
		QColor color,
		const style::icon &icon) {
	auto hq = PainterHighQualityEnabler(p);
	auto bg = color;
	bg.setAlphaF(0.18);
	p.setPen(Qt::NoPen);
	p.setBrush(bg);
	p.drawRoundedRect(
		rect,
		st::exteraThreatTileRadius,
		st::exteraThreatTileRadius);
	icon.paint(
		p,
		QPoint(
			rect.x() + (rect.width() - icon.width()) / 2,
			rect.y() + (rect.height() - icon.height()) / 2),
		rect.x() * 2 + rect.width(),
		color);
}

void PaintChevron(QPainter &p, QPoint center, Chevron direction) {
	if (direction == Chevron::None) {
		return;
	}
	auto hq = PainterHighQualityEnabler(p);
	auto pen = QPen(st::windowSubTextFg);
	pen.setWidthF(style::ConvertScaleExact(1.8));
	pen.setCapStyle(Qt::RoundCap);
	pen.setJoinStyle(Qt::RoundJoin);
	p.setPen(pen);
	p.setBrush(Qt::NoBrush);
	const auto a = style::ConvertScaleExact(4.);
	const auto b = style::ConvertScaleExact(2.);
	const auto c = QPointF(center);
	auto points = std::array<QPointF, 3>();
	switch (direction) {
	case Chevron::Right:
		points = { c + QPointF(-b, -a), c + QPointF(b, 0), c + QPointF(-b, a) };
		break;
	case Chevron::Down:
		points = { c + QPointF(-a, -b), c + QPointF(0, b), c + QPointF(a, -b) };
		break;
	case Chevron::Up:
		points = { c + QPointF(-a, b), c + QPointF(0, -b), c + QPointF(a, b) };
		break;
	case Chevron::None:
		break;
	}
	p.drawPolyline(points.data(), int(points.size()));
}

void PaintCardBackground(not_null<Ui::RpWidget*> card) {
	card->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(card);
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBgOver);
		p.drawRoundedRect(
			card->rect(),
			st::exteraInstallCardRadius,
			st::exteraInstallCardRadius);
	}, card->lifetime());
}

[[nodiscard]] not_null<Ui::VerticalLayout*> AddCard(
		not_null<Ui::GenericBox*> box) {
	const auto card = box->addRow(
		object_ptr<Ui::VerticalLayout>(box),
		st::exteraInstallCardMargin);
	PaintCardBackground(card);
	return card;
}

class ThreatRow final : public Ui::AbstractButton {
public:
	ThreatRow(
		QWidget *parent,
		QColor color,
		const style::icon &icon,
		const QString &title,
		const QString &about,
		Chevron chevron)
	: AbstractButton(parent)
	, _color(color)
	, _icon(icon)
	, _chevron(chevron)
	, _title(this, title, st::exteraThreatTitle)
	, _about(this, about, st::exteraThreatAbout) {
		_title->setAttribute(Qt::WA_TransparentForMouseEvents);
		_about->setAttribute(Qt::WA_TransparentForMouseEvents);
	}

	void setChevron(Chevron chevron) {
		_chevron = chevron;
		update();
	}

protected:
	int resizeGetHeight(int newWidth) override {
		const auto &padding = st::exteraThreatRowPadding;
		const auto tile = st::exteraThreatTile;
		const auto left = padding.left() + tile + st::exteraThreatTextSkip;
		const auto right = padding.right()
			+ (_chevron == Chevron::None ? 0 : st::exteraThreatTile / 2);
		const auto available = std::max(newWidth - left - right, 1);
		_title->resizeToWidth(available);
		_about->resizeToWidth(available);
		const auto text = _title->height() + _about->height();
		const auto inner = std::max(tile, text);
		const auto top = padding.top() + (inner - text) / 2;
		_title->moveToLeft(left, top, newWidth);
		_about->moveToLeft(left, top + _title->height(), newWidth);
		_tileTop = padding.top() + (inner - tile) / 2;
		return padding.top() + inner + padding.bottom();
	}

	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		if (isOver() || isDown()) {
			auto hq = PainterHighQualityEnabler(p);
			p.setPen(Qt::NoPen);
			p.setBrush(st::windowBgRipple);
			p.drawRoundedRect(
				rect(),
				st::exteraInstallCardRadius,
				st::exteraInstallCardRadius);
		}
		const auto &padding = st::exteraThreatRowPadding;
		const auto tile = st::exteraThreatTile;
		PaintTile(
			p,
			QRect(padding.left(), _tileTop, tile, tile),
			_color,
			_icon);
		PaintChevron(
			p,
			QPoint(
				width() - padding.right() - st::exteraThreatTile / 4,
				height() / 2),
			_chevron);
	}

	void onStateChanged(State was, StateChangeSource source) override {
		update();
	}

private:
	const QColor _color;
	const style::icon &_icon;
	Chevron _chevron = Chevron::None;
	object_ptr<Ui::FlatLabel> _title;
	object_ptr<Ui::FlatLabel> _about;
	int _tileTop = 0;

};

struct Chip {
	const style::icon *icon = nullptr;
	QString text;
	QColor color;
};

class ChipsRow final : public Ui::RpWidget {
public:
	ChipsRow(QWidget *parent, std::vector<Chip> chips)
	: RpWidget(parent)
	, _chips(std::move(chips)) {
		setAttribute(Qt::WA_TransparentForMouseEvents);
	}

protected:
	int resizeGetHeight(int newWidth) override {
		_rects.clear();
		const auto &padding = st::exteraThreatChipsPadding;
		const auto gap = st::exteraThreatChipsGap;
		const auto height = st::exteraThreatChipHeight;
		const auto available = newWidth - padding.left() - padding.right();
		auto x = 0;
		auto y = 0;
		for (const auto &chip : _chips) {
			const auto width = chipWidth(chip);
			if (x > 0 && x + width > available) {
				x = 0;
				y += height + gap;
			}
			_rects.push_back(QRect(padding.left() + x, y, width, height));
			x += width + gap;
		}
		return _chips.empty()
			? 0
			: (y + height + padding.bottom());
	}

	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		auto hq = PainterHighQualityEnabler(p);
		const auto &padding = st::exteraThreatChipPadding;
		const auto &font = st::exteraThreatChipFont;
		for (auto i = 0; i != int(_chips.size()); ++i) {
			const auto &chip = _chips[i];
			const auto rect = _rects[i];
			auto bg = chip.color;
			bg.setAlphaF(0.18);
			p.setPen(Qt::NoPen);
			p.setBrush(bg);
			p.drawRoundedRect(
				rect,
				st::exteraThreatChipRadius,
				st::exteraThreatChipRadius);
			const auto icon = chip.icon;
			icon->paint(
				p,
				QPoint(
					rect.x() + padding.left(),
					rect.y() + (rect.height() - icon->height()) / 2),
				width(),
				chip.color);
			p.setPen(chip.color);
			p.setFont(font);
			p.drawText(
				rect.x()
					+ padding.left()
					+ icon->width()
					+ st::exteraThreatChipSkip,
				rect.y() + (rect.height() - font->height) / 2 + font->ascent,
				chip.text);
		}
	}

private:
	[[nodiscard]] int chipWidth(const Chip &chip) const {
		const auto &padding = st::exteraThreatChipPadding;
		return padding.left()
			+ chip.icon->width()
			+ st::exteraThreatChipSkip
			+ st::exteraThreatChipFont->width(chip.text)
			+ padding.right();
	}

	std::vector<Chip> _chips;
	std::vector<QRect> _rects;

};

[[nodiscard]] const style::FlatLabel &CodeLabelStyle() {
	static const auto result = [] {
		auto copy = st::exteraThreatAbout;
		copy.textFg = st::windowFg;
		copy.style.font = st::exteraThreatAbout.style.font->monospace();
		return copy;
	}();
	return result;
}

[[nodiscard]] const style::FlatLabel &CodeNumberStyle() {
	static const auto result = [] {
		auto copy = st::exteraThreatAbout;
		copy.style.font = st::exteraThreatAbout.style.font->monospace();
		return copy;
	}();
	return result;
}

class CodeLines final : public Ui::RpWidget {
public:
	CodeLines(QWidget *parent, const QJsonObject &data)
	: RpWidget(parent) {
		for (const auto &value : data.value(u"lines"_q).toArray()) {
			const auto line = value.toArray();
			auto number = object_ptr<Ui::FlatLabel>(
				this,
				QString::number(line.at(0).toInt()),
				CodeNumberStyle());
			auto text = object_ptr<Ui::FlatLabel>(
				this,
				line.at(1).toString(),
				CodeLabelStyle());
			text->setSelectable(true);
			_lines.push_back({ std::move(number), std::move(text) });
		}
		const auto shown = int(_lines.size());
		const auto total = data.value(u"total"_q).toInt();
		if (total > shown) {
			_more.create(
				this,
				tr::lng_oxd_threats_more(
					tr::now,
					lt_amount,
					QString::number(total - shown)),
				CodeNumberStyle());
		}
	}

protected:
	int resizeGetHeight(int newWidth) override {
		const auto &margin = st::exteraThreatCodeMargin;
		const auto &padding = st::exteraThreatCodePadding;
		const auto left = margin.left() + padding.left();
		const auto number = st::exteraThreatCodeNumber;
		const auto available = std::max(
			newWidth
				- margin.left()
				- margin.right()
				- padding.left()
				- padding.right()
				- number,
			1);
		auto top = padding.top();
		for (auto &[label, text] : _lines) {
			label->resizeToWidth(number);
			label->moveToLeft(left, top, newWidth);
			text->resizeToWidth(available);
			text->moveToLeft(left + number, top, newWidth);
			top += text->height() + st::exteraThreatCodeLineSkip;
		}
		if (_more) {
			_more->resizeToWidth(available + number);
			_more->moveToLeft(left, top, newWidth);
			top += _more->height() + st::exteraThreatCodeLineSkip;
		}
		top += padding.bottom() - st::exteraThreatCodeLineSkip;
		_block = QRect(
			margin.left(),
			0,
			newWidth - margin.left() - margin.right(),
			top);
		return top + margin.bottom();
	}

	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBgRipple);
		p.drawRoundedRect(
			_block,
			st::exteraThreatChipRadius,
			st::exteraThreatChipRadius);
	}

private:
	struct Line {
		object_ptr<Ui::FlatLabel> number;
		object_ptr<Ui::FlatLabel> text;
	};
	std::vector<Line> _lines;
	object_ptr<Ui::FlatLabel> _more = { nullptr };
	QRect _block;

};

class ClampedText final : public Ui::RpWidget {
public:
	ClampedText(QWidget *parent, const style::FlatLabel &st)
	: RpWidget(parent)
	, _label(this, st)
	, _limit(st::exteraDescriptionLines
		* (st.style.lineHeight
			? st.style.lineHeight
			: st.style.font->height)) {
	}

	[[nodiscard]] not_null<Ui::FlatLabel*> label() const {
		return _label.data();
	}
	[[nodiscard]] rpl::producer<bool> clampedValue() const {
		return _clamped.value();
	}
	void expand() {
		_expanded = true;
		resizeToWidth(width());
	}

protected:
	int resizeGetHeight(int newWidth) override {
		_label->resizeToWidth(newWidth);
		_label->moveToLeft(0, 0, newWidth);
		const auto full = _label->height();
		_clamped = !_expanded && (full > _limit + _limit / 5);
		return _clamped.current() ? _limit : full;
	}

private:
	object_ptr<Ui::FlatLabel> _label;
	const int _limit = 0;
	bool _expanded = false;
	rpl::variable<bool> _clamped = false;

};

void ShowThreatsBox(
		not_null<Window::SessionController*> controller,
		const QString &path,
		std::vector<Threat> threats) {
	const auto locations = Call(u"capability_lines"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setStyle(st::exteraInstallBox);
		box->setWidth(st::exteraInstallWidth);
		box->setNoContentMargin(true);
		const auto sections = std::array{
			std::pair{ ThreatLevel::Danger, tr::lng_oxd_threats_section_danger(tr::now) },
			std::pair{ ThreatLevel::Attention, tr::lng_oxd_threats_section_attention(tr::now) },
			std::pair{ ThreatLevel::Other, tr::lng_oxd_threats_section_other(tr::now) },
		};
		for (const auto &[level, title] : sections) {
			auto list = std::vector<Threat>();
			for (const auto &threat : threats) {
				if (threat.level == level) {
					list.push_back(threat);
				}
			}
			if (list.empty()) {
				continue;
			}
			box->addRow(
				object_ptr<Ui::FlatLabel>(
					box,
					title,
					st::exteraThreatSectionTitle),
				st::exteraThreatSectionPadding);
			const auto card = box->addRow(
				object_ptr<Ui::VerticalLayout>(box),
				style::margins(
					st::exteraInstallCardMargin.left(),
					0,
					st::exteraInstallCardMargin.right(),
					0));
			PaintCardBackground(card);
			for (const auto &threat : list) {
				const auto data = locations.value(threat.key).toObject();
				const auto expandable = !data.value(u"lines"_q)
					.toArray()
					.isEmpty();
				const auto row = card->add(object_ptr<ThreatRow>(
					card,
					ThreatColor(threat.level),
					*threat.icon,
					threat.title,
					threat.about,
					expandable ? Chevron::Down : Chevron::None));
				if (!expandable) {
					row->setAttribute(Qt::WA_TransparentForMouseEvents);
					continue;
				}
				const auto lines = card->add(
					object_ptr<Ui::SlideWrap<CodeLines>>(
						card,
						object_ptr<CodeLines>(card, data)));
				lines->hide(anim::type::instant);
				const auto opened = (threat.level == ThreatLevel::Danger);
				if (opened) {
					lines->show(anim::type::instant);
					row->setChevron(Chevron::Up);
				}
				row->setClickedCallback([=] {
					const auto shown = !lines->toggled();
					lines->toggle(shown, anim::type::normal);
					row->setChevron(shown ? Chevron::Up : Chevron::Down);
				});
			}
		}
		if (threats.empty()) {
			box->addRow(
				object_ptr<Ui::FlatLabel>(
					box,
					tr::lng_oxd_threats_none(tr::now),
					st::exteraAbout),
				st::exteraAboutPadding);
		}
		const auto close = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				tr::lng_close(),
				st::exteraInstallCancel),
			st::exteraInstallButtonMargin);
		close->setFullRadius(true);
		close->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		close->setClickedCallback([=] { box->closeBox(); });
		box->widthValue() | rpl::on_next([=](int width) {
			const auto margin = st::exteraInstallButtonMargin;
			close->setFullWidth(width - margin.left() - margin.right());
		}, close->lifetime());
		Ui::AddSkip(box->verticalLayout(), st::exteraInstallCancelMargin.bottom());
	}), Ui::LayerOption::KeepOther);
}

void AddThreatsSummary(
		not_null<Ui::GenericBox*> box,
		not_null<Window::SessionController*> controller,
		const QString &path,
		std::vector<Threat> threats) {
	auto danger = 0;
	auto attention = 0;
	for (const auto &threat : threats) {
		if (threat.level == ThreatLevel::Danger) {
			++danger;
		} else if (threat.level == ThreatLevel::Attention) {
			++attention;
		}
	}
	const auto color = danger
		? st::attentionButtonFg->c
		: attention
		? st::historyPeer3UserpicBg->c
		: st::historyPeer2UserpicBg->c;
	const auto title = danger
		? tr::lng_oxd_threats_found(tr::now)
		: attention
		? tr::lng_oxd_threats_attention(tr::now)
		: tr::lng_oxd_threats_none(tr::now);
	const auto about = danger
		? tr::lng_oxd_threats_dangerous_amount(
			tr::now,
			lt_amount,
			QString::number(danger))
		: attention
		? tr::lng_oxd_threats_attention_amount(
			tr::now,
			lt_amount,
			QString::number(attention))
		: threats.empty()
		? tr::lng_oxd_threats_nothing(tr::now)
		: tr::lng_oxd_threats_other_amount(
			tr::now,
			lt_amount,
			QString::number(threats.size()));
	const auto card = AddCard(box);
	const auto row = card->add(object_ptr<ThreatRow>(
		card,
		color,
		(danger || attention) ? st::exteraThreatAlert : st::exteraThreatOk,
		title,
		about,
		threats.empty() ? Chevron::None : Chevron::Right));
	if (threats.empty()) {
		row->setAttribute(Qt::WA_TransparentForMouseEvents);
		return;
	}
	auto chips = std::vector<Chip>();
	for (const auto &threat : threats) {
		const auto i = ranges::find(chips, threat.chipText, &Chip::text);
		if (i == end(chips)) {
			chips.push_back({
				.icon = threat.chip,
				.text = threat.chipText,
				.color = ThreatColor(threat.level),
			});
		}
	}
	card->add(object_ptr<ChipsRow>(card, std::move(chips)));
	const auto weak = base::make_weak(controller);
	row->setClickedCallback([=] {
		if (const auto strong = weak.get()) {
			ShowThreatsBox(strong, path, threats);
		}
	});
}

void AddDescription(
		not_null<Ui::GenericBox*> box,
		const TextWithEntities &text,
		const Ui::Text::MarkedContext &context) {
	const auto card = AddCard(box);
	const auto clamped = card->add(
		object_ptr<ClampedText>(card, st::exteraInstallDescription),
		st::exteraInstallCardPadding);
	clamped->label()->setMarkedText(text, context);
	SetupLinks(clamped->label(), box);
	const auto more = card->add(
		object_ptr<Ui::SlideWrap<Ui::LinkButton>>(
			card,
			object_ptr<Ui::LinkButton>(
				card,
				tr::lng_oxd_description_more(tr::now))),
		st::exteraDescriptionMore);
	more->toggleOn(clamped->clampedValue(), anim::type::instant);
	more->entity()->setClickedCallback([=] {
		clamped->expand();
	});
}

void AddTopActions(
		not_null<Ui::GenericBox*> box,
		not_null<Window::SessionController*> controller,
		const QString &path,
		const QString &description) {
	const auto size = st::exteraTopActionSize;
	const auto count = description.isEmpty() ? 1 : 2;
	const auto actions = Ui::CreateChild<Ui::RpWidget>(box.get());
	actions->resize(size * count, size);
	actions->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(actions);
		auto hq = PainterHighQualityEnabler(p);
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBgOver);
		p.drawRoundedRect(actions->rect(), size / 2., size / 2.);
	}, actions->lifetime());
	const auto addButton = [&](int index, const style::icon &icon, Fn<void()> callback) {
		const auto button = Ui::CreateChild<Ui::AbstractButton>(actions);
		button->setGeometry(index * size, 0, size, size);
		button->paintRequest() | rpl::on_next([=, &icon] {
			auto p = QPainter(button);
			icon.paintInCenter(p, button->rect());
		}, button->lifetime());
		button->setClickedCallback(std::move(callback));
	};
	auto index = 0;
	if (!description.isEmpty()) {
		addButton(index++, st::exteraTopActionTranslate, [=] {
			controller->show(
				Box(
					Ui::TranslateBox,
					controller->session().user(),
					MsgId(),
					TextWithEntities{ description },
					false),
				Ui::LayerOption::KeepOther);
		});
	}
	addButton(index, st::exteraTopActionCode, [=] {
		ShowSourceBox(controller, path);
	});
	box->widthValue() | rpl::on_next([=](int width) {
		const auto &margin = st::exteraTopActionsMargin;
		actions->moveToLeft(
			width - margin.right() - actions->width(),
			margin.top(),
			width);
		actions->raise();
	}, actions->lifetime());
	crl::on_main(actions, [=] { actions->raise(); });
}

constexpr auto kForceInstallCooldown = 15;
constexpr auto kForceConfirmCooldown = 3;

not_null<Ui::RoundButton*> AddCooldownButton(
		not_null<Ui::GenericBox*> box,
		const style::RoundButton &st,
		const style::margins &margin,
		int seconds,
		Fn<QString(int)> textFor,
		Fn<void()> onReady) {
	struct State {
		rpl::variable<int> left;
		base::Timer timer;
		Ui::Animations::Simple shake;
		int baseX = 0;
	};
	const auto state = box->lifetime().make_state<State>();
	state->left = seconds;
	const auto button = box->addRow(
		object_ptr<Ui::RoundButton>(box, rpl::single(QString()), st),
		margin);
	button->setText(state->left.value() | rpl::map([=](int left) {
		return textFor(left);
	}));
	button->setFullRadius(true);
	button->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
	button->setClickedCallback([=] {
		if (state->left.current() > 0) {
			if (!state->shake.animating()) {
				state->baseX = button->x();
				state->shake.start([=] {
					const auto progress = state->shake.value(1.);
					const auto offset = std::sin(progress * 3.14159265 * 6.)
						* (1. - progress)
						* style::ConvertScale(10);
					button->move(
						state->baseX + int(offset),
						button->y());
				}, 0., 1., 500);
			}
			return;
		}
		onReady();
	});
	state->timer.setCallback([=] {
		const auto left = state->left.current() - 1;
		state->left = std::max(left, 0);
		if (left <= 0) {
			state->timer.cancel();
		}
	});
	state->timer.callEach(1000);
	box->boxClosing() | rpl::on_next([=] {
		state->timer.cancel();
	}, box->lifetime());
	box->widthValue() | rpl::on_next([=](int width) {
		button->setFullWidth(width - margin.left() - margin.right());
	}, button->lifetime());
	return button;
}

} // namespace

void AddSourcePill(
		not_null<Ui::GenericBox*> box,
		not_null<Window::SessionController*> controller,
		bool trusted) {
	const auto text = trusted
		? tr::lng_extera_plugins_trusted_source(tr::now)
		: tr::lng_extera_plugins_unknown_source(tr::now);
	const auto &font = st::exteraInstallPillFont;
	const auto &icon = trusted
		? st::exteraInstallPuzzle
		: st::exteraInstallShield;
	const auto padding = st::exteraInstallPillPadding;
	const auto width = padding.left()
		+ icon.width()
		+ st::exteraInstallPillSkip
		+ font->width(text)
		+ padding.right();
	const auto widget = box->addRow(
		object_ptr<Ui::AbstractButton>(box),
		st::exteraInstallPillMargin);
	widget->resize(width, st::exteraInstallPillHeight);
	widget->paintRequest() | rpl::on_next([=] {
		auto p = QPainter(widget);
		auto hq = PainterHighQualityEnabler(p);
		const auto color = trusted
			? st::windowActiveTextFg->c
			: st::attentionButtonFg->c;
		auto bg = color;
		bg.setAlphaF(0.16);
		const auto left = (widget->width() - width) / 2;
		const auto rect = QRect(left, 0, width, widget->height());
		p.setPen(Qt::NoPen);
		p.setBrush(bg);
		p.drawRoundedRect(rect, rect.height() / 2., rect.height() / 2.);
		const auto iconLeft = left + padding.left();
		icon.paint(
			p,
			QPoint(iconLeft, (rect.height() - icon.height()) / 2),
			widget->width(),
			color);
		p.setPen(color);
		p.setFont(font);
		p.drawText(
			iconLeft + icon.width() + st::exteraInstallPillSkip,
			(rect.height() - font->height) / 2 + font->ascent,
			text);
	}, widget->lifetime());
	widget->setClickedCallback([=] {
		controller->showToast(trusted
			? tr::lng_extera_plugins_trusted_info(tr::now)
			: tr::lng_extera_plugins_unknown_info(tr::now));
	});
}

void ShowInstallBoxResolved(
		not_null<Window::SessionController*> controller,
		const QString &path,
		bool trusted,
		bool trustOnInstall = false,
		bool forceInstall = false) {
	const auto meta = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	if (meta.isEmpty()) {
		controller->showToast(tr::lng_extera_plugins_bad_file(tr::now));
		return;
	}
	const auto id = meta.value(u"id"_q).toString();
	auto installed = QString();
	auto exists = false;
	for (const auto &entry : Call(u"list"_q, QJsonObject()).toArray()) {
		const auto info = entry.toObject();
		if (info.value(u"id"_q).toString() == id) {
			exists = true;
			installed = info.value(u"version"_q).toString();
		}
	}
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setStyle(st::exteraInstallBox);
		box->setWidth(st::exteraInstallWidth);
		box->setNoContentMargin(true);
		const auto context = Core::TextContext({
			.session = &controller->session(),
		});
		AddInstallIcon(box, controller, PluginIconValue(meta.value(u"icon"_q)));
		box->addRow(
			object_ptr<Ui::FlatLabel>(
				box,
				rpl::single(meta.value(u"name"_q).toString()),
				st::exteraInstallName),
			st::exteraInstallNamePadding,
			style::al_top);

		const auto version = meta.value(u"version"_q).toString();
		const auto author = meta.value(u"author"_q).toString();
		auto line = TextWithEntities();
		if (!version.isEmpty()) {
			line.append(tr::lng_extera_plugins_version(tr::now) + ' ');
			if (exists && !installed.isEmpty()) {
				line.append(TextWithEntities{
					installed,
					{ EntityInText(EntityType::StrikeOut, 0, installed.size()) },
				});
				line.append(QString::fromUtf8(" \xE2\x86\x92 "));
			}
			line.append(version);
		}
		if (!author.isEmpty()) {
			if (!line.empty()) {
				line.append(QString::fromUtf8(" \xE2\x80\xA2 "));
			}
			line.append(WithLinks(author));
		}
		if (!line.empty()) {
			const auto label = box->addRow(
				object_ptr<Ui::FlatLabel>(box, st::exteraInstallVersion),
				st::exteraInstallVersionPadding,
			style::al_top);
			label->setMarkedText(line, context);
			SetupLinks(label, box);
		}
		AddSourcePill(box, controller, trusted);

		const auto description = meta.value(u"description"_q).toString();
		AddTopActions(box, controller, path, description);
		if (!description.isEmpty()) {
			AddDescription(box, WithLinks(description), context);
		}
		const auto requirements = meta.value(u"requirements"_q).toArray();
		if (!requirements.isEmpty()) {
			auto names = QStringList();
			for (const auto &requirement : requirements) {
				const auto name = requirement.toString().trimmed();
				if (!name.isEmpty()) {
					names.push_back(name);
				}
			}
			if (!names.isEmpty()) {
				box->addRow(
					object_ptr<Ui::FlatLabel>(
						box,
						rpl::single(tr::lng_oxd_plugin_dependencies(
							tr::now) + u"\n"_q + names.join(u", "_q)),
						st::exteraAbout),
					st::exteraAboutPadding);
			}
		}
		AddThreatsSummary(
			box,
			controller,
			path,
			CollectThreats(meta.value(u"capabilities"_q).toObject()));
		const auto safeMode = Extera::Bool(u"plugins_safe_mode"_q);
		if (safeMode) {
			box->addRow(
				object_ptr<Ui::FlatLabel>(
					box,
					tr::lng_oxd_plugin_safe_install_info(),
					st::exteraAbout),
				st::exteraAboutPadding);
		}

		const auto install = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				exists
					? tr::lng_extera_plugins_update()
					: tr::lng_extera_plugins_install(),
				st::exteraInstallButton),
			st::exteraInstallButtonMargin);
		const auto cancel = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				tr::lng_cancel(),
				st::exteraInstallCancel),
			st::exteraInstallCancelMargin);
		for (const auto button : { install, cancel }) {
			button->setFullRadius(true);
			button->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		}
		box->widthValue() | rpl::on_next([=](int width) {
			const auto margin = st::exteraInstallButtonMargin;
			const auto full = width - margin.left() - margin.right();
			install->setFullWidth(full);
			cancel->setFullWidth(full);
		}, install->lifetime());
		cancel->setClickedCallback([=] { box->closeBox(); });
		install->setClickedCallback([=] {
			const auto name = meta.value(u"name"_q).toString();
			const auto safeModeAtInstall = Extera::Bool(
				u"plugins_safe_mode"_q);
			auto info = QJsonObject();
			if (forceInstall) {
				info = Call(u"force_install"_q, QJsonObject{
					{ u"path"_q, path },
				}).toObject();
			} else {
				if (trustOnInstall) {
					Call(u"trust"_q, QJsonObject{
						{ u"path"_q, path },
					});
				}
				info = Call(u"install"_q, QJsonObject{
					{ u"path"_q, path },
				}).toObject();
			}
			box->closeBox();
			notifyListChanged();
			const auto error = info.value(u"error"_q).toString();
			auto toast = QString();
			if (!error.isEmpty()) {
				toast = tr::lng_extera_plugins_install_failed(tr::now);
			} else if (safeModeAtInstall) {
				toast = tr::lng_oxd_plugin_safe_install_info(tr::now);
			} else if (exists) {
				toast = tr::lng_extera_plugins_updated(
					tr::now,
					lt_name,
					name);
			} else {
				toast = tr::lng_extera_plugins_installed_name(
					tr::now,
					lt_name,
					name);
			}
			controller->showToast(toast);
		});
	}));
}

void PaintPuzzle(QPainter &p, QRectF rect, QColor color) {
	static const auto renderer = std::make_shared<QSvgRenderer>(
		QByteArray(R"oxd(<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><path d="M21.60,9.52 C21.60,9.52 21.61,9.52 21.61,9.52 C22.27,10.20 23.00,10.97 23.00,12.00 C23.00,13.03 22.27,13.80 21.61,14.48 C21.24,14.87 20.87,15.27 20.72,15.61 C20.59,15.93 20.57,16.45 20.56,16.97 C20.56,16.98 20.56,16.98 20.56,16.99 C20.55,17.93 20.53,19.03 19.77,19.77 C19.03,20.53 17.93,20.55 16.99,20.56 C16.98,20.56 16.98,20.56 16.97,20.56 C16.45,20.57 15.93,20.59 15.61,20.72 C15.27,20.87 14.87,21.23 14.48,21.60 C14.48,21.60 14.48,21.61 14.48,21.61 C13.80,22.27 13.03,23.00 12.00,23.00 C10.97,23.00 10.20,22.27 9.52,21.61 C9.13,21.24 8.73,20.87 8.39,20.72 C8.07,20.59 7.55,20.57 7.03,20.56 C7.02,20.56 7.02,20.56 7.01,20.56 C6.07,20.55 4.97,20.53 4.23,19.77 C3.47,19.03 3.45,17.93 3.44,16.99 C3.44,16.98 3.44,16.98 3.44,16.97 C3.43,16.45 3.41,15.93 3.28,15.61 C3.13,15.27 2.77,14.87 2.40,14.48 C2.40,14.48 2.39,14.48 2.39,14.48 C1.73,13.80 1.00,13.03 1.00,12.00 C1.00,10.97 1.73,10.20 2.39,9.52 C2.76,9.13 3.13,8.73 3.28,8.39 C3.41,8.07 3.43,7.55 3.44,7.03 C3.44,7.01 3.44,6.99 3.44,6.97 C3.47,6.03 3.48,4.96 4.23,4.23 C4.97,3.47 6.07,3.45 7.01,3.44 C7.02,3.44 7.02,3.44 7.03,3.44 C7.55,3.43 8.07,3.41 8.39,3.28 C8.73,3.13 9.13,2.77 9.52,2.40 C9.52,2.40 9.52,2.39 9.52,2.39 C10.20,1.73 10.97,1.00 12.00,1.00 C13.03,1.00 13.80,1.73 14.48,2.39 C14.87,2.76 15.27,3.13 15.61,3.28 C15.93,3.41 16.45,3.43 16.97,3.44 C16.98,3.44 16.98,3.44 16.99,3.44 C17.93,3.45 19.03,3.47 19.77,4.23 C20.53,4.97 20.55,6.07 20.56,7.01 C20.56,7.02 20.56,7.02 20.56,7.03 C20.57,7.55 20.59,8.07 20.72,8.39 C20.87,8.73 21.23,9.13 21.60,9.52 Z" fill="#ffffff" fill-opacity="0.3" transform="translate(256 256) scale(21.33) translate(-12 -12)"/><path d="M14.52,12.66 C14.52,14.80 17.00,14.49 17.00,14.49 C17.00,14.52 17.00,14.55 17.00,14.58 C17.00,15.84 17.00,16.47 16.61,16.86 C16.22,17.25 15.59,17.25 14.33,17.25 C12.78,17.25 11.22,17.25 9.67,17.25 C8.41,17.25 7.78,17.25 7.39,16.86 C7.00,16.47 7.00,15.84 7.00,14.58 C7.00,13.30 7.00,12.01 7.00,10.72 C7.00,9.47 7.00,8.83 7.39,8.44 C7.78,8.06 8.41,8.06 9.67,8.06 C9.82,8.06 9.98,8.06 10.13,8.06 C10.13,8.06 9.82,5.58 12.01,5.58 C14.21,5.58 13.89,8.06 13.89,8.06 C14.04,8.06 14.19,8.06 14.33,8.06 C15.59,8.06 16.22,8.06 16.61,8.44 C17.00,8.83 17.00,9.47 17.00,10.72 C17.00,10.75 17.00,10.79 17.00,10.82 C17.00,10.82 14.52,10.51 14.52,12.65 C14.52,12.65 14.52,12.65 14.52,12.66 Z" fill="none" stroke="#ffffff" stroke-width="1.322" stroke-linecap="round" stroke-linejoin="round" transform="translate(256 256) scale(14.5) translate(-12 -11.415)"/></svg>)oxd"));
	static auto cache = base::flat_map<
		std::tuple<int, int, int, QRgb>,
		QImage>();
	const auto ratio = style::DevicePixelRatio();
	const auto pixels = (rect.size() * ratio).toSize();
	const auto key = std::make_tuple(
		pixels.width(),
		pixels.height(),
		ratio,
		color.rgba());
	auto i = cache.find(key);
	if (i == end(cache)) {
		if (cache.size() > 32) {
			cache.clear();
		}
		auto image = QImage(pixels, QImage::Format_ARGB32_Premultiplied);
		image.fill(Qt::transparent);
		{
			auto q = QPainter(&image);
			auto hq = PainterHighQualityEnabler(q);
			renderer->render(&q, QRectF(QPointF(), QSizeF(pixels)));
			q.setCompositionMode(QPainter::CompositionMode_SourceIn);
			q.fillRect(image.rect(), color);
		}
		image.setDevicePixelRatio(ratio);
		i = cache.emplace(key, std::move(image)).first;
	}
	p.drawImage(rect.topLeft(), i->second);
}

QString HighlightPythonCode(const QString &source) {
	if (source.isEmpty()) {
		return QString();
	}
	const auto textColor = st::windowFg->c.name(QColor::HexRgb);
	const auto mutedColor = st::windowSubTextFg->c.name(QColor::HexRgb);
	const auto accentColor = st::windowActiveTextFg->c.name(QColor::HexRgb);
	auto escaped = source.toHtmlEscaped();
	QStringList lines = escaped.split('\n');
	static const QRegularExpression commentRegex(u"(#.*$)"_q);
	static const QRegularExpression stringRegex(u"(&quot;.*?&quot;|&#39;.*?&#39;)"_q);
	static const QRegularExpression keywordRegex(u"\\b(def|class|import|from|return|if|elif|else|for|while|try|except|finally|with|as|in|is|not|and|or|pass|break|continue|lambda|yield|global|nonlocal|assert|async|await|True|False|None)\\b"_q);
	static const QRegularExpression numberRegex(u"\\b(\\d+)\\b"_q);
	static const QRegularExpression decoratorRegex(u"(@[a-zA-Z0-9_]+)"_q);

	QString result = u"<div style=\"font-family: 'Consolas', 'Cascadia Code', 'Fira Code', monospace; font-size: 13px; line-height: 1.5; color: %1; white-space: pre-wrap;\">"_q
		.arg(textColor);
	for (auto &line : lines) {
		auto commentMatch = commentRegex.match(line);
		QString commentPart;
		if (commentMatch.hasMatch()) {
			int commentIdx = commentMatch.capturedStart();
			commentPart = u"<span style=\"color: %1; font-style: italic;\">"_q
				.arg(mutedColor)
				+ line.mid(commentIdx)
				+ u"</span>"_q;
			line = line.left(commentIdx);
		}
		line.replace(
			stringRegex,
			u"<span style=\"color: %1;\">\\1</span>"_q.arg(accentColor));
		line.replace(
			keywordRegex,
			u"<span style=\"color: %1; font-weight: bold;\">\\1</span>"_q
				.arg(accentColor));
		line.replace(
			numberRegex,
			u"<span style=\"color: %1;\">\\1</span>"_q.arg(mutedColor));
		line.replace(
			decoratorRegex,
			u"<span style=\"color: %1;\">\\1</span>"_q.arg(accentColor));

		result += line + commentPart + u"<br/>"_q;
	}
	result += u"</div>"_q;
	return result;
}

class CodeViewWidget final : public Ui::RpWidget {
public:
	CodeViewWidget(QWidget *parent, const QString &source) : Ui::RpWidget(parent) {
		auto edit = new QTextEdit(this);
		edit->setReadOnly(true);
		const auto refreshPalette = [=] {
			edit->setStyleSheet(u"QTextEdit { background-color: %1; color: %2; border: 1px solid %3; border-radius: 8px; padding: 10px; }"_q
				.arg(st::boxBg->c.name(QColor::HexRgb))
				.arg(st::windowFg->c.name(QColor::HexRgb))
				.arg(st::boxDividerBg->c.name(QColor::HexRgb)));
			if (source.isEmpty()) {
				edit->setPlainText(tr::lng_oxd_plugin_code_empty(tr::now));
			} else {
				edit->setHtml(HighlightPythonCode(source));
			}
		};
		refreshPalette();
		style::PaletteChanged() | rpl::on_next(refreshPalette, lifetime());
		resize(st::boxWideWidth * 3 / 2 - st::boxRowPadding.left() - st::boxRowPadding.right(), 360);
		sizeValue() | rpl::on_next([=](QSize s) {
			edit->resize(s);
		}, lifetime());
	}
};

void ShowSourceBox(
		not_null<Window::SessionController*> controller,
		const QString &path) {
	const auto source = Call(u"source"_q, QJsonObject{
		{ u"path"_q, path },
	}).toString();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setTitle(rpl::single(QFileInfo(path).fileName()));
		box->setWidth(st::boxWideWidth * 3 / 2);
		box->setMaxHeight(st::boxWideWidth * 2);
		box->addRow(
			object_ptr<CodeViewWidget>(box, source),
			st::boxRowPadding);
		box->addButton(tr::lng_oxd_plugin_code_copy(), [=] {
			QGuiApplication::clipboard()->setText(source);
			controller->showToast(tr::lng_oxd_plugin_code_copied(tr::now));
		});
		box->addButton(tr::lng_close(), [=] { box->closeBox(); });
	}));
}

void ShowForceConfirmBox(
		not_null<Window::SessionController*> controller,
		const QString &path,
		QString title,
		QString warning) {
	const auto meta = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setStyle(st::exteraInstallBox);
		box->setWidth(st::exteraInstallWidth);
		box->setNoContentMargin(true);
		AddInstallIcon(box, controller, PluginIconValue(meta.value(u"icon"_q)));
		box->addRow(
			object_ptr<Ui::FlatLabel>(
				box,
				title,
				st::exteraInstallName),
			st::exteraInstallNamePadding,
			style::al_top);
		AddSourcePill(box, controller, false);
		const auto card = AddCard(box);
		card->add(
			object_ptr<Ui::FlatLabel>(
				card,
				warning,
				st::exteraInstallDescription),
			st::exteraInstallCardPadding);
		AddCooldownButton(
			box,
			st::exteraForceConfirm,
			st::exteraForceConfirmMargin,
			kForceConfirmCooldown,
			[](int left) {
				return (left > 0)
					? tr::lng_oxd_force_install_wait(
						tr::now,
						lt_seconds,
						QString::number(left))
					: tr::lng_oxd_force_install(tr::now);
			},
			[=] {
				box->closeBox();
				ShowInstallBoxResolved(controller, path, false, false, true);
			});
		const auto cancel = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				rpl::single(tr::lng_oxd_force_cancel(tr::now)),
				st::exteraInstallCancel),
			st::exteraInstallCancelMargin);
		cancel->setFullRadius(true);
		cancel->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		cancel->setClickedCallback([=] { box->closeBox(); });
		box->widthValue() | rpl::on_next([=](int width) {
			const auto margin = st::exteraInstallCancelMargin;
			cancel->setFullWidth(width - margin.left() - margin.right());
		}, cancel->lifetime());
		Ui::AddSkip(box->verticalLayout(), st::exteraInstallCancelMargin.bottom());
	}), Ui::LayerOption::CloseOther);
}

void ShowDangerBox(
		not_null<Window::SessionController*> controller,
		const QString &path) {
	const auto meta = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setStyle(st::exteraInstallBox);
		box->setWidth(st::exteraInstallWidth);
		box->setNoContentMargin(true);
		AddInstallIcon(box, controller, PluginIconValue(meta.value(u"icon"_q)));
		box->addRow(
			object_ptr<Ui::FlatLabel>(
				box,
				tr::lng_oxd_plugin_danger_title(),
				st::exteraInstallName),
			st::exteraInstallNamePadding,
			style::al_top);
		AddSourcePill(box, controller, false);
		const auto card = AddCard(box);
		card->add(
			object_ptr<Ui::FlatLabel>(
				card,
				tr::lng_oxd_plugin_danger_text(tr::now),
				st::exteraInstallDescription),
			st::exteraInstallCardPadding);
		const auto close = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				rpl::single(tr::lng_close(tr::now)),
				st::exteraInstallCancel),
			st::exteraInstallButtonMargin);
		close->setFullRadius(true);
		close->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		close->setClickedCallback([=] { box->closeBox(); });
		AddCooldownButton(
			box,
			st::exteraForceButton,
			st::exteraForceButtonMargin,
			kForceInstallCooldown,
			[](int left) {
				return (left > 0)
					? tr::lng_oxd_force_anyway_wait(
						tr::now,
						lt_seconds,
						QString::number(left))
					: tr::lng_oxd_force_anyway(tr::now);
			},
			[=] {
				ShowForceConfirmBox(
					controller,
					path,
					tr::lng_oxd_force_confirm_title(tr::now),
					tr::lng_oxd_force_danger_text(tr::now));
			});
		box->widthValue() | rpl::on_next([=](int width) {
			const auto margin = st::exteraInstallButtonMargin;
			close->setFullWidth(width - margin.left() - margin.right());
		}, close->lifetime());
		Ui::AddSkip(box->verticalLayout(), st::exteraInstallCancelMargin.bottom());
	}), Ui::LayerOption::CloseOther);
}

void ShowUnknownBlockedBox(
		not_null<Window::SessionController*> controller,
		const QString &path) {
	const auto meta = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setStyle(st::exteraInstallBox);
		box->setWidth(st::exteraInstallWidth);
		box->setNoContentMargin(true);
		AddInstallIcon(box, controller, PluginIconValue(meta.value(u"icon"_q)));
		box->addRow(
			object_ptr<Ui::FlatLabel>(
				box,
				tr::lng_extera_plugins_unknown_source(),
				st::exteraInstallName),
			st::exteraInstallNamePadding,
			style::al_top);
		AddSourcePill(box, controller, false);
		const auto card = AddCard(box);
		card->add(
			object_ptr<Ui::FlatLabel>(
				card,
				tr::lng_oxd_plugin_unknown_blocked(tr::now),
				st::exteraInstallDescription),
			st::exteraInstallCardPadding);
		const auto settings = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				rpl::single(tr::lng_extera_safe_mode_open(tr::now)),
				st::exteraInstallButton),
			st::exteraInstallButtonMargin);
		settings->setFullRadius(true);
		settings->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		settings->setClickedCallback([=] {
			box->closeBox();
			UrlClickHandler::Open(u"tg://settings/extera/plugins"_q);
		});
		const auto close = box->addRow(
			object_ptr<Ui::RoundButton>(
				box,
				rpl::single(tr::lng_close(tr::now)),
				st::exteraInstallCancel),
			st::exteraInstallCancelMargin);
		close->setFullRadius(true);
		close->setTextTransform(Ui::RoundButtonTextTransform::NoTransform);
		close->setClickedCallback([=] { box->closeBox(); });
		AddCooldownButton(
			box,
			st::exteraForceButton,
			st::exteraInstallCancelMargin,
			kForceInstallCooldown,
			[](int left) {
				return (left > 0)
					? tr::lng_oxd_force_anyway_wait(
						tr::now,
						lt_seconds,
						QString::number(left))
					: tr::lng_oxd_force_anyway(tr::now);
			},
			[=] {
				ShowForceConfirmBox(
					controller,
					path,
					tr::lng_oxd_force_confirm_title(tr::now),
					tr::lng_oxd_force_unknown_text(tr::now));
			});
		box->widthValue() | rpl::on_next([=](int width) {
			const auto buttonMargin = st::exteraInstallButtonMargin;
			const auto full = width
				- buttonMargin.left()
				- buttonMargin.right();
			settings->setFullWidth(full);
			const auto closeMargin = st::exteraInstallCancelMargin;
			close->setFullWidth(
				width - closeMargin.left() - closeMargin.right());
		}, settings->lifetime());
		Ui::AddSkip(box->verticalLayout(), st::exteraInstallCancelMargin.bottom());
	}), Ui::LayerOption::CloseOther);
}

void ShowUnknownSourcesWarning(
		not_null<Window::SessionController*> controller,
		Fn<void(bool)> done) {
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		struct State {
			rpl::variable<int> left = 30;
			base::Timer timer;
			Ui::Animations::Simple shake;
			bool confirmed = false;
			int baseX = 0;
		};
		const auto state = box->lifetime().make_state<State>();
		box->setTitle(tr::lng_extera_plugins_unknown());
		box->addRow(
			object_ptr<Ui::FlatLabel>(
				box,
				tr::lng_oxd_unknown_warning(tr::rich),
				st::boxLabel),
			st::boxRowPadding);
		const auto confirm = box->addButton(
			state->left.value() | rpl::map([](int left) {
				return (left > 0)
					? tr::lng_oxd_unknown_allow_wait(
						tr::now,
						lt_seconds,
						QString::number(left))
					: tr::lng_extera_plugins_unknown_allow(tr::now);
			}),
			[=] {},
			st::attentionBoxButton);
		confirm->setClickedCallback([=] {
			if (state->left.current() > 0) {
				if (!state->shake.animating()) {
					state->baseX = confirm->x();
					state->shake.start([=] {
						const auto progress = state->shake.value(1.);
						const auto offset = std::sin(progress * 3.14159265 * 6.)
							* (1. - progress)
							* style::ConvertScale(10);
						confirm->move(
							state->baseX + int(offset),
							confirm->y());
					}, 0., 1., 500);
				}
				return;
			}
			state->confirmed = true;
			done(true);
			box->closeBox();
		});
		const auto cancel = box->addButton(
			tr::lng_cancel(),
			[=] { box->closeBox(); });
		// "Allow (30 s)" + "Cancel" don't fit the 320px default box.
		Extera::FitBoxToButtons(
			box,
			{ confirm, cancel },
			st::boxWideWidth * 3 / 2);
		state->timer.setCallback([=] {
			const auto left = state->left.current() - 1;
			state->left = std::max(left, 0);
			if (left <= 0) {
				state->timer.cancel();
			}
		});
		state->timer.callEach(1000);
		box->boxClosing() | rpl::on_next([=] {
			if (!state->confirmed) {
				done(false);
			}
		}, box->lifetime());
	}));
}

void ShowInstallBox(
		not_null<Window::SessionController*> controller,
		const QString &path,
		bool trusted) {
	const auto meta = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	if (meta.isEmpty()) {
		controller->showToast(tr::lng_extera_plugins_bad_file(tr::now));
		return;
	}
	const auto capabilities = meta.value(u"capabilities"_q).toObject();
	if (!capabilities.value(u"obfuscation"_q).toArray().isEmpty()) {
		ShowDangerBox(controller, path);
		return;
	}
	if (trusted) {
		ShowInstallBoxResolved(controller, path, true, true);
		return;
	}
	if (Call(u"is_trusted"_q, QJsonObject{ { u"path"_q, path } }).toBool()) {
		ShowInstallBoxResolved(controller, path, true);
		return;
	}
	controller->showToast(tr::lng_oxd_plugin_checking_source(tr::now));
	const auto weak = base::make_weak(controller);
	Extera::PluginTrust::Verify(&controller->session(), path, [=](bool ok) {
		const auto strong = weak.get();
		if (!strong) {
			return;
		}
		if (ok) {
			ShowInstallBoxResolved(strong, path, true, true);
		} else if (Extera::Bool(u"plugins_unknown_sources"_q)) {
			ShowInstallBoxResolved(strong, path, false);
		} else {
			ShowUnknownBlockedBox(strong, path);
		}
	});
}

void ChooseAndInstall(not_null<Window::SessionController*> controller) {
	FileDialog::GetOpenPath(
		Core::App().getFileDialogParent(),
		tr::lng_extera_plugins_install(tr::now),
		u"oxDesktop Plugin (*.plugin *.elyx *.eaf *.elyx.zip *.eaf.zip);;Python (*.py);;All Files (*.*)"_q,
		[=](FileDialog::OpenResult &&result) {
			if (!result.paths.isEmpty()) {
				ShowPluginInstallReview(
					controller,
					result.paths.front(),
					false);
			}
		});
}

void AddChatMenuItems(
		const Fn<void(QString, Fn<void()>)> &add,
		not_null<PeerData*> peer) {
	if (!Started()) {
		return;
	}
	const auto dialog = DialogId(peer);
	for (const auto &item : MenuItems(u"chat_action_menu"_q)) {
		const auto id = item.id;
		add(item.text, [=] {
			ClickMenuItem(id, QJsonObject{
				{ u"peer"_q, double(dialog) },
			});
		});
	}
}

void AddMessageMenuItems(
		not_null<Ui::PopupMenu*> menu,
		not_null<HistoryItem*> item) {
	if (!Started()) {
		return;
	}
	const auto dialog = DialogId(item->history()->peer);
	const auto messageId = item->id.bare;
	const auto text = item->originalText().text;
	for (const auto &entry : MenuItems(u"message_context_menu"_q)) {
		const auto id = entry.id;
		menu->addAction(entry.text, [=] {
			ClickMenuItem(id, QJsonObject{
				{ u"peer"_q, double(dialog) },
				{ u"message_id"_q, double(messageId) },
				{ u"message_text"_q, text },
			});
		}, &st::menuIconBotCommands);
	}
}

} // namespace Extera::Plugins
