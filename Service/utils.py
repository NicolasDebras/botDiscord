import random
import traceback
import unicodedata
from datetime import datetime, UTC

import discord
import db
from Service import github_issues

from config import ADMIN_ROLE_NAME, GM_ROLE_NAME, MEMBRE_ROLE_NAME, CALLER_ROLE_NAME, DEFAULT_BAL_RATE, GUILD_ID as _MAIN_GUILD_ID


# ── HELPER : log d'erreur hors flux slash command ─────────────────────────────
async def log_error(
    source: str, error: BaseException,
    guild_id: int | None = None, user_id: int | str | None = None,
    report_issue: bool = True,
) -> None:
    """Enregistre une erreur en base pour /errors (et son issue GitHub si configuré et
    report_issue) — point d'entrée unique : handler des commandes slash (bot.tree.error),
    listeners, tâches de fond et callbacks de composants."""
    print(f"[{source}] {type(error).__name__}: {error}")
    tb_str = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    print(tb_str)
    entry = {
        "ts":            datetime.now(UTC),
        "guild_id":      guild_id,
        "command":       source,
        "user_id":       str(user_id) if user_id is not None else None,
        "error_type":    type(error).__name__,
        "error_message": str(error),
        "traceback":     tb_str,
    }
    try:
        entry["id"] = await db.add_error_log(
            command=entry["command"],
            error_type=entry["error_type"],
            error_message=entry["error_message"],
            traceback_str=tb_str,
            guild_id=guild_id,
            user_id=entry["user_id"],
        )
    except Exception as e:
        print(f"[log_error] Impossible d'enregistrer l'erreur en base : {e}")
        return
    if report_issue:
        github_issues.schedule_report(entry)


def image_signature(interaction: discord.Interaction) -> str:
    """Signature des images de build/compo : « Serveur · Bot » (pseudo du bot sur ce serveur s'il en a un)."""
    from albion_create_image_build import signature_text
    guild = interaction.guild
    bot = (guild.me.display_name if guild and guild.me else None) or getattr(interaction.client.user, "name", "")
    return signature_text(guild.name if guild else "", bot)


def fmt_silver(n: int) -> str:
    """Formate un montant en silver avec espaces comme séparateur de milliers."""
    return f"{n:,}".replace(",", " ")


def split_message(text: str, limit: int = 2000) -> list[str]:
    """Découpe un texte en morceaux de `limit` caractères max (limite Discord),
    en coupant entre les lignes ; une ligne trop longue est coupée net."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        chunks.append(current)
    return chunks or [""]


# ── HELPER : vérification du rôle admin ──────────────────────────────────────
def is_admin(member: discord.Member) -> bool:
    return (
        member.guild_permissions.administrator
        or any(r.name == ADMIN_ROLE_NAME for r in member.roles)
    )


# ── HELPER : qui peut nommer/retirer les admins du site web (/webadmin) ──────
def can_manage_web_admins(member: discord.Member) -> bool:
    return (
        member.guild_permissions.administrator
        or any(r.name == GM_ROLE_NAME for r in member.roles)
    )


# ── HELPER : vérification du rôle membre ─────────────────────────────────────
def role_name_key(name: str) -> str:
    """Nom de rôle réduit à ses lettres/chiffres, sans accents ni casse ni « s » final :
    « 🌸 Membres », « membre » et « MEMBRE » donnent tous « membre »."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    key = "".join(c for c in plain.casefold() if c.isalnum())
    return key[:-1] if len(key) > 1 and key.endswith("s") else key


_MEMBRE_KEYS = {role_name_key(n) for n in (ADMIN_ROLE_NAME, GM_ROLE_NAME, MEMBRE_ROLE_NAME)}

# Rôle Membre choisi dans /config (guild_id → role_id), chargé au démarrage.
_membre_role_ids: dict[int, int] = {}


def set_membre_role_id(guild_id: int, role_id: int | None) -> None:
    if role_id:
        _membre_role_ids[guild_id] = role_id
    else:
        _membre_role_ids.pop(guild_id, None)


def is_membre(member: discord.Member) -> bool:
    """Admin Discord, rôle Membre configuré dans /config, ou rôle nommé Membre/Officier/
    Maitre de guilde (variantes de casse, accents, emoji ou pluriel acceptées)."""
    if member.guild_permissions.administrator:
        return True
    guild = getattr(member, "guild", None)
    configured = _membre_role_ids.get(guild.id) if guild else None
    return any(
        (configured and r.id == configured) or role_name_key(r.name) in _MEMBRE_KEYS
        for r in member.roles
    )


# ── HELPER : vérification du rôle Caller ou admin ────────────────────────────
def is_caller_or_admin(member: discord.Member) -> bool:
    return (
        member.guild_permissions.administrator
        or any(r.name in (ADMIN_ROLE_NAME, GM_ROLE_NAME, CALLER_ROLE_NAME) for r in member.roles)
    )


# ── HELPER : un rôle peut-il être distribué automatiquement ? ────────────────
# (rôles auto-attribuables, rôle d'arrivée, rôle de validation de candidature)
DANGEROUS_PERMS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels", "manage_webhooks",
    "manage_messages", "kick_members", "ban_members", "moderate_members", "mention_everyone",
)
STAFF_ROLE_NAMES = (ADMIN_ROLE_NAME, GM_ROLE_NAME)


def role_grant_refusal(role, actor=None, protected_names=STAFF_ROLE_NAMES, protected_ids=()) -> str | None:
    """Raison du refus si `role` ne doit pas être distribué automatiquement, sinon None.
    `actor` (celui qui configure) : le rôle doit être sous son rôle le plus haut
    (sauf propriétaire du serveur) — sinon un Officier pourrait distribuer un rôle supérieur au sien."""
    if role.is_default():
        return "@everyone ne peut pas être distribué"
    if role.managed:
        return f"**{role.name}** est géré par une intégration (bot, boost…)"
    if role.name in protected_names or role.id in protected_ids:
        return f"**{role.name}** est un rôle de staff"
    bad = [p for p in DANGEROUS_PERMS if getattr(role.permissions, p, False)]
    if bad:
        return f"**{role.name}** a des permissions sensibles ({', '.join(bad)})"
    if actor is not None and actor.id != actor.guild.owner_id and role.position >= actor.top_role.position:
        return f"**{role.name}** n'est pas en dessous de ton rôle le plus haut"
    return None


# ── HELPER : /kick (passage AFK) — qui peut viser qui ────────────────────────
def kick_refusal(actor, target) -> str | None:
    """Raison du refus si `actor` ne peut pas retirer les rôles de `target`, sinon None."""
    if target.bot:
        return "Impossible de passer un bot AFK."
    if target.id == target.guild.owner_id:
        return "Impossible de passer le propriétaire du serveur AFK."
    if is_admin(target) or can_manage_web_admins(target):
        return "Impossible de passer un officier ou le maître de guilde AFK."
    if actor.id != actor.guild.owner_id and target.top_role.position >= actor.top_role.position:
        return "Ce joueur a un rôle égal ou supérieur au tien."
    return None


# ── HELPERS : settings persistants (taux de rachat, etc.) ────────────────────
async def load_settings(guild_id: int = 0) -> dict:
    rate = await db.get_bal_rate(guild_id)
    return {"bal_rate": rate}


async def save_settings(data: dict, guild_id: int = 0) -> None:
    await db.set_bal_rate(guild_id, data.get("bal_rate", DEFAULT_BAL_RATE))


# ── HELPERS : log BAL ─────────────────────────────────────────────────────────
async def append_bal_log(action: str, by, entries: list, template: str = "", guild_id: int = 0) -> None:
    """`by` = l'auteur (membre Discord) : pseudo affiché + id (stable, pour les stats du site)."""
    await db.append_bal_log(action, by.display_name, entries, template, guild_id, by_id=by.id)


BAL_LIMIT = 20_000_000

MESSAGES_BAL_LIMIT = [
    "Ayo {mention} t'as **{total}** silver de BAL qui traîne… la guilde est pas une banque, viens récupérer ta thune gros merdeux 💸",
    "Réveille-toi {mention} 😤 T'as **{total}** silver de BAL qui prend la poussière. La guilde te garde pas la monnaie indéfiniment, bouge toi le fion.",
    "Sérieusement {mention} ? **{total}** silver de BAL et tu viens pas les chercher ? On est une guilde, pas un coffre-fort. Viens récupérer ça ou je t'envoie le recouvrement 🏦",
    "{mention} t'as **{total}** silver de BAL. La guilde te l'a pas mise de côté pour faire joli. Viens chercher ton fric, cornichon 🥒",
]


async def notify_bal_limit(bot: discord.Client, user_id: int, new_total: int, guild_id: int = 0) -> None:
    """Envoie un DM si la BAL franchit BAL_LIMIT à la hausse (une seule fois).
    Remet le flag à false si la BAL repasse sous BAL_LIMIT.
    Les messages sont réservés au serveur principal."""
    uid_str = str(user_id)
    if guild_id != _MAIN_GUILD_ID:
        return
    if new_total >= BAL_LIMIT:
        if await db.get_is_alerted(uid_str, guild_id):
            return  # déjà alerté, on ne respamme pas
        try:
            user = await bot.fetch_user(user_id)
            msg  = random.choice(MESSAGES_BAL_LIMIT).format(mention=user.mention, total=fmt_silver(new_total))
            await user.send(msg)
        except Exception:
            pass
        await db.set_is_alerted(uid_str, True, guild_id)
    else:
        await db.set_is_alerted(uid_str, False, guild_id)


async def load_bal_log(action: str | None = None, guild_id: int = 0) -> list:
    return await db.get_bal_log(action, guild_id)


# ── SELECT : choix d'une activité en cours ───────────────────────────────────
SELECT_MAX_OPTIONS = 25  # limite Discord d'un menu déroulant


def select_activities(activities: dict, guild_id: int = 0) -> list:
    """Activités proposables dans un menu : celles du serveur (ou sans serveur), les plus récentes
    d'abord (l'id de message Discord croît avec le temps), au plus 25."""
    picked = [
        (msg_id, data) for msg_id, data in activities.items()
        if not guild_id or data.get("guild_id", 0) in (0, guild_id)
    ]
    picked.sort(key=lambda item: int(item[0]), reverse=True)
    return picked[:SELECT_MAX_OPTIONS]


class ActivitySelect(discord.ui.Select):
    """Liste déroulante qui affiche les activités en cours, filtrées par guild si guild_id fourni."""

    def __init__(self, callback_fn, placeholder: str = "🗡️ Choisis une activité...", guild_id: int = 0):
        from Service.activites import activities   # import tardif

        self._callback_fn = callback_fn
        options = []
        for msg_id, data in select_activities(activities, guild_id):
            label = data.get("thread_name") or data["template"] or "Sans template"
            desc  = f"Par {data['creator']} • {sum(len(v) for v in data['slots'].values())}/{data['max_players']} joueurs"
            options.append(discord.SelectOption(label=label[:100], description=desc[:100], value=str(msg_id)))

        if not options:
            options = [discord.SelectOption(label="Aucune activité en cours", value="none")]

        super().__init__(placeholder=placeholder, min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        try:
            await self._callback_fn(interaction, self.values[0])
        except Exception as e:
            await log_error(
                "ActivitySelect", e,
                guild_id=interaction.guild.id if interaction.guild else None,
                user_id=interaction.user.id if interaction.user else None,
            )
            msg = "❌ Erreur inattendue — détail enregistré pour le staff (`/errors`)."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
