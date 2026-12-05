"""
db.py — Couche d'accès PostgreSQL (asyncpg).
Remplace tous les fichiers JSON (activities.json, bal.json, bal_log.json,
templates.json, settings.json).
"""
import json
import asyncpg
from datetime import datetime, UTC

from config import DEFAULT_BAL_RATE

_pool: asyncpg.Pool | None = None


def _jloads(v):
    """Décode du JSONB : renvoie v tel quel si déjà un dict/list, sinon json.loads."""
    if isinstance(v, (dict, list)):
        return v
    return json.loads(v)


# ── INIT ──────────────────────────────────────────────────────────────────────

async def init_db(database_url: str) -> None:
    global _pool
    _pool = await asyncpg.create_pool(database_url, min_size=1, max_size=5)
    async with _pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS activities (
                message_id          BIGINT PRIMARY KEY,
                channel_id          BIGINT    NOT NULL,
                creator             TEXT      NOT NULL,
                template            TEXT,
                max_players         INT       NOT NULL,
                bal                 BOOLEAN   NOT NULL DEFAULT FALSE,
                created_at          TIMESTAMPTZ NOT NULL,
                slots               JSONB     NOT NULL DEFAULT '{}',
                waitlist            JSONB     NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS bal (
                user_id  TEXT PRIMARY KEY,
                amount   BIGINT NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS bal_log (
                id       SERIAL PRIMARY KEY,
                ts       TIMESTAMPTZ NOT NULL,
                action   TEXT        NOT NULL,
                by_user  TEXT        NOT NULL,
                entries  JSONB       NOT NULL
            );

            CREATE TABLE IF NOT EXISTS custom_templates (
                name  TEXT PRIMARY KEY,
                data  JSONB NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key    TEXT PRIMARY KEY,
                value  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS player_profiles (
                user_id          TEXT PRIMARY KEY,
                ig_name          TEXT        NOT NULL DEFAULT '',
                initial_pve_fame BIGINT      NOT NULL DEFAULT 0,
                initial_pvp_fame BIGINT      NOT NULL DEFAULT 0,
                current_pve_fame BIGINT      NOT NULL DEFAULT 0,
                current_pvp_fame BIGINT      NOT NULL DEFAULT 0,
                fame_updated_at  TIMESTAMPTZ,
                joined_at        TIMESTAMPTZ,
                acti_count       INT         NOT NULL DEFAULT 0,
                recruitment_info TEXT        NOT NULL DEFAULT '',
                is_membre        BOOLEAN     NOT NULL DEFAULT FALSE
            );
        """)
        # Migrations : colonnes ajoutées après le schéma initial
        for col, default in [
            ("depart",             "'Libre'"),
            ("tier",               "''"),
            ("custom_description", "''"),
        ]:
            await conn.execute(
                f"ALTER TABLE activities ADD COLUMN IF NOT EXISTS {col} TEXT NOT NULL DEFAULT {default}"
            )
        from config import GUILD_ID as _GUILD_ID_ACT
        await conn.execute(
            "ALTER TABLE activities ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        await conn.execute(f"UPDATE activities SET guild_id = {_GUILD_ID_ACT} WHERE guild_id = 0")
        # Inscriptions sur validation du caller (/acti validation:True)
        await conn.execute("""
            ALTER TABLE activities ADD COLUMN IF NOT EXISTS creator_id BIGINT  NOT NULL DEFAULT 0;
            ALTER TABLE activities ADD COLUMN IF NOT EXISTS validation BOOLEAN NOT NULL DEFAULT FALSE;
            ALTER TABLE activities ADD COLUMN IF NOT EXISTS pending    JSONB   NOT NULL DEFAULT '[]'::jsonb;
            ALTER TABLE activities ADD COLUMN IF NOT EXISTS start_at   TIMESTAMPTZ;
        """)
        await conn.execute(
            "ALTER TABLE bal ADD COLUMN IF NOT EXISTS is_alerted BOOLEAN NOT NULL DEFAULT FALSE"
        )
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS recruitment_info TEXT NOT NULL DEFAULT ''"
        )
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS is_membre BOOLEAN NOT NULL DEFAULT FALSE"
        )
        for col, default in [
            ("current_pve_fame", "0"),
            ("current_pvp_fame", "0"),
        ]:
            await conn.execute(
                f"ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS {col} BIGINT NOT NULL DEFAULT {default}"
            )
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS fame_updated_at TIMESTAMPTZ"
        )
        await conn.execute(
            "ALTER TABLE bal_log ADD COLUMN IF NOT EXISTS template TEXT NOT NULL DEFAULT ''"
        )
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS last_acti_at TIMESTAMPTZ"
        )
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS recruitment_tickets (
                user_id    TEXT PRIMARY KEY,
                thread_id  BIGINT      NOT NULL,
                created_at TIMESTAMPTZ NOT NULL
            )
        """)

        # ── Migration guild_id sur bal ────────────────────────────────────────
        await conn.execute(
            "ALTER TABLE bal ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        # Backfill : données existantes → serveur principal
        from config import GUILD_ID as _GUILD_ID
        await conn.execute(f"UPDATE bal SET guild_id = {_GUILD_ID} WHERE guild_id = 0")

        # Recréer la PK en composite si elle est encore simple
        pk_cols = await conn.fetch("""
            SELECT column_name FROM information_schema.key_column_usage
            WHERE table_name = 'bal' AND constraint_name = 'bal_pkey'
            ORDER BY ordinal_position
        """)
        if [r['column_name'] for r in pk_cols] == ['user_id']:
            await conn.execute("ALTER TABLE bal DROP CONSTRAINT bal_pkey")
            await conn.execute("ALTER TABLE bal ADD PRIMARY KEY (user_id, guild_id)")

        # bal.amount INT → BIGINT (INT déborde à 2,1 milliards de silver)
        amount_type = await conn.fetchval("""
            SELECT data_type FROM information_schema.columns
            WHERE table_name = 'bal' AND column_name = 'amount'
        """)
        if amount_type == "integer":
            await conn.execute("ALTER TABLE bal ALTER COLUMN amount TYPE BIGINT")

        # ── Migration guild_id sur bal_log ────────────────────────────────────
        await conn.execute(
            "ALTER TABLE bal_log ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        await conn.execute(f"UPDATE bal_log SET guild_id = {_GUILD_ID} WHERE guild_id = 0")
        # Ajustement d'un payout depuis le panel admin du site (action « ajustbal ») :
        # id de la ligne finacti/paybal corrigée (l'original n'est jamais réécrit)
        await conn.execute("ALTER TABLE bal_log ADD COLUMN IF NOT EXISTS ref_id INTEGER")
        # Id Discord de l'auteur (by_user = pseudo affiché, qui change) : le site regroupe
        # les « top callers » par id. NULL sur les lignes antérieures.
        await conn.execute("ALTER TABLE bal_log ADD COLUMN IF NOT EXISTS by_user_id BIGINT")

        # ── Migration guild_id sur player_profiles ────────────────────────────
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        await conn.execute(f"UPDATE player_profiles SET guild_id = {_GUILD_ID} WHERE guild_id = 0")

        pk_cols_pp = await conn.fetch("""
            SELECT column_name FROM information_schema.key_column_usage
            WHERE table_name = 'player_profiles' AND constraint_name = 'player_profiles_pkey'
            ORDER BY ordinal_position
        """)
        if [r['column_name'] for r in pk_cols_pp] == ['user_id']:
            await conn.execute("ALTER TABLE player_profiles DROP CONSTRAINT player_profiles_pkey")
            await conn.execute("ALTER TABLE player_profiles ADD PRIMARY KEY (user_id, guild_id)")

        # ── Migration guild_id sur custom_templates ───────────────────────────
        await conn.execute(
            "ALTER TABLE custom_templates ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        await conn.execute(f"UPDATE custom_templates SET guild_id = {_GUILD_ID} WHERE guild_id = 0")

        pk_cols_ct = await conn.fetch("""
            SELECT column_name FROM information_schema.key_column_usage
            WHERE table_name = 'custom_templates' AND constraint_name = 'custom_templates_pkey'
            ORDER BY ordinal_position
        """)
        if [r['column_name'] for r in pk_cols_ct] == ['name']:
            await conn.execute("ALTER TABLE custom_templates DROP CONSTRAINT custom_templates_pkey")
            await conn.execute("ALTER TABLE custom_templates ADD PRIMARY KEY (name, guild_id)")

        # ── Migration guild_id sur recruitment_tickets ────────────────────────
        await conn.execute(
            "ALTER TABLE recruitment_tickets ADD COLUMN IF NOT EXISTS guild_id BIGINT NOT NULL DEFAULT 0"
        )
        await conn.execute(f"UPDATE recruitment_tickets SET guild_id = {_GUILD_ID} WHERE guild_id = 0")

        pk_cols_rt = await conn.fetch("""
            SELECT column_name FROM information_schema.key_column_usage
            WHERE table_name = 'recruitment_tickets' AND constraint_name = 'recruitment_tickets_pkey'
            ORDER BY ordinal_position
        """)
        if [r['column_name'] for r in pk_cols_rt] == ['user_id']:
            await conn.execute("ALTER TABLE recruitment_tickets DROP CONSTRAINT recruitment_tickets_pkey")
            await conn.execute("ALTER TABLE recruitment_tickets ADD PRIMARY KEY (user_id, guild_id)")

        # ── Migration ancien format img:{nom}/desc:{nom} → img:{guild_id}:{nom} ──
        old_overrides = await conn.fetch(
            "SELECT key, value FROM settings WHERE key LIKE 'img:%' OR key LIKE 'desc:%'"
        )
        for row in old_overrides:
            parts = row["key"].split(":")
            if len(parts) == 2:  # ancien format, pas encore de guild_id dans la clé
                prefix, name = parts
                new_key = f"{prefix}:{_GUILD_ID}:{name}"
                await conn.execute("""
                    INSERT INTO settings (key, value) VALUES ($1, $2)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """, new_key, row["value"])
                await conn.execute("DELETE FROM settings WHERE key = $1", row["key"])

        # ── Config recrutement par serveur ────────────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS recruitment_config (
                guild_id             BIGINT PRIMARY KEY,
                rules_channel_id     BIGINT,
                category_id          BIGINT,
                recruitment_role_id  BIGINT,
                candidat_role_id     BIGINT
            )
        """)
        await conn.execute(
            "ALTER TABLE recruitment_config ADD COLUMN IF NOT EXISTS validated_role_id BIGINT"
        )

        # ── Salons vocaux temporaires ──────────────────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS voice_hubs (
                channel_id     BIGINT PRIMARY KEY,
                guild_id       BIGINT NOT NULL,
                category_id    BIGINT,
                name_template  TEXT   NOT NULL DEFAULT '🔊 {pseudo}',
                user_limit     INT    NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS temp_voice_channels (
                channel_id  BIGINT PRIMARY KEY,
                guild_id    BIGINT NOT NULL,
                owner_id    BIGINT NOT NULL,
                hub_id      BIGINT NOT NULL
            );
        """)

        # ── Messages bienvenue / au revoir + rôle par défaut par serveur ───────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS member_events_config (
                guild_id            BIGINT PRIMARY KEY,
                welcome_channel_id  BIGINT,
                welcome_message     TEXT,
                goodbye_channel_id  BIGINT,
                goodbye_message     TEXT
            )
        """)
        await conn.execute(
            "ALTER TABLE member_events_config ADD COLUMN IF NOT EXISTS default_role_id BIGINT"
        )
        await conn.execute(
            "ALTER TABLE member_events_config ADD COLUMN IF NOT EXISTS welcome_image TEXT"
        )

        # ── Fame hebdomadaire sur player_profiles ────────────────────────────────
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS weekly_pve_fame BIGINT"
        )
        await conn.execute(
            "ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS weekly_pvp_fame BIGINT"
        )

        # ── Rôles recap sur recruitment_config ──────────────────────────────────
        await conn.execute(
            "ALTER TABLE recruitment_config ADD COLUMN IF NOT EXISTS membre_role_id BIGINT"
        )
        await conn.execute(
            "ALTER TABLE recruitment_config ADD COLUMN IF NOT EXISTS absent_role_id BIGINT"
        )

        # ── Locations d'armes ────────────────────────────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS locations (
                id            SERIAL      PRIMARY KEY,
                guild_id      BIGINT      NOT NULL,
                user_id       TEXT        NOT NULL,
                user_name     TEXT        NOT NULL,
                arme          TEXT        NOT NULL,
                started_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                jours_ecoules INT         NOT NULL DEFAULT 0,
                caution       BIGINT      NOT NULL DEFAULT 0,
                price_per_day BIGINT      NOT NULL DEFAULT 100000,
                is_closed     BOOLEAN     NOT NULL DEFAULT FALSE,
                closed_at     TIMESTAMPTZ
            )
        """)
        # migration si table existait avec l'ancienne colonne duree_jours
        await conn.execute(
            "ALTER TABLE locations ADD COLUMN IF NOT EXISTS jours_ecoules INT NOT NULL DEFAULT 0"
        )

        # ── Messages de rôles auto-attribuables (boutons) ───────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS self_role_menus (
                message_id  BIGINT PRIMARY KEY,
                channel_id  BIGINT NOT NULL,
                guild_id    BIGINT NOT NULL,
                roles       JSONB  NOT NULL DEFAULT '[]'
            )
        """)

        # ── Salon d'annonces des mises à jour du bot ────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS update_announce_config (
                guild_id      BIGINT PRIMARY KEY,
                channel_id    BIGINT NOT NULL,
                last_version  TEXT
            )
        """)

        # ── Journal des erreurs de commandes slash ──────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS error_log (
                id             SERIAL      PRIMARY KEY,
                ts             TIMESTAMPTZ NOT NULL,
                guild_id       BIGINT,
                command        TEXT        NOT NULL,
                user_id        TEXT,
                error_type     TEXT        NOT NULL,
                error_message  TEXT        NOT NULL,
                traceback      TEXT        NOT NULL
            )
        """)
        # Marquée corrigée depuis le site (toutes les similaires) ou par la fermeture de son issue
        await conn.execute(
            "ALTER TABLE error_log ADD COLUMN IF NOT EXISTS is_fixed BOOLEAN NOT NULL DEFAULT FALSE"
        )
        await conn.execute("ALTER TABLE error_log ADD COLUMN IF NOT EXISTS github_issue INT")
        # Issues GitHub ouvertes par le bot : une par bug (commande + type d'erreur), gardée
        # au-delà de la purge 30 j de error_log pour ne pas rouvrir un doublon.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS error_issues (
                issue_number  INT         PRIMARY KEY,
                command       TEXT        NOT NULL,
                error_type    TEXT        NOT NULL,
                created_at    TIMESTAMPTZ NOT NULL,
                closed_at     TIMESTAMPTZ
            )
        """)

        # ── Nettoyage ponctuel : suppression de tous les templates custom ──────
        # (les templates par défaut ont été vidés dans config.py — RAID AVA BN
        # gardé en commentaire). Guardé par un flag pour ne s'exécuter qu'une fois.
        already_purged = await conn.fetchval(
            "SELECT value FROM settings WHERE key = 'purge_templates_20260928'"
        )
        if not already_purged:
            await conn.execute("DELETE FROM custom_templates")
            await conn.execute("""
                INSERT INTO settings (key, value) VALUES ('purge_templates_20260928', 'done')
                ON CONFLICT (key) DO NOTHING
            """)

        # ── Bibliothèque de builds (site web) ───────────────────────────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS builds (
                id               SERIAL      PRIMARY KEY,
                guild_id         BIGINT      NOT NULL,
                name             TEXT        NOT NULL,
                role             TEXT        NOT NULL,
                type_acti        TEXT        NOT NULL DEFAULT 'PVP',
                weapon           TEXT        NOT NULL DEFAULT '',
                notes            TEXT        NOT NULL DEFAULT '',
                image            TEXT        NOT NULL DEFAULT '',
                created_by       TEXT        NOT NULL,
                created_by_name  TEXT        NOT NULL,
                created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        # Équipement du build choisi sur le site (objets Albion) :
        # {"mainhand": "2H_HOLYSTAFF", "head": "HEAD_CLOTH_SET2", ...}
        await conn.execute(
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS items JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
        # Sorts imposés, par id d'objet sans tier : {"2H_LONGBOW": {"q": "MULTISHOT2", "p": "…"}},
        # plus "@shoes" = sort de bottes imposé, bottes au choix (format de la lib d'images)
        await conn.execute(
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS spells JSONB NOT NULL DEFAULT '{}'::jsonb"
        )

        # ── Rôle staff du site web (création/modif builds + compos) ────────────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS web_staff_config (
                guild_id       BIGINT PRIMARY KEY,
                staff_role_id  BIGINT NOT NULL
            )
        """)

        # ── Admins du site web (au-dessus du staff) — gérés via /webadmin ──────
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS web_admins (
                guild_id  BIGINT      NOT NULL,
                user_id   BIGINT      NOT NULL,
                added_by  BIGINT      NOT NULL,
                added_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (guild_id, user_id)
            )
        """)

        # ── Modèles de compos publics (bibliothèque du site, partagés entre serveurs) ─
        # Écrits par le site uniquement ; `data` = compo au format template avec ses builds
        # « figés » (nom, rôle, équipement…), puisque les builds sont propres à chaque serveur.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS public_compos (
                id               SERIAL      PRIMARY KEY,
                name             TEXT        NOT NULL,
                description      TEXT        NOT NULL DEFAULT '',
                type_acti        TEXT        NOT NULL DEFAULT 'PVP',
                image            TEXT        NOT NULL DEFAULT '',
                data             JSONB       NOT NULL,
                source_guild_id  BIGINT      NOT NULL,
                author_id        TEXT        NOT NULL,
                author_name      TEXT        NOT NULL DEFAULT '',
                created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                imports          INT         NOT NULL DEFAULT 0
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS public_compos_source ON public_compos (source_guild_id)"
        )

        # ── Historique des activités terminées (stats d'activité du site) ─────
        # Une ligne par fin d'acti (/finacti, fin libre, annulation) ; gardé 6 mois.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS activity_log (
                id           SERIAL      PRIMARY KEY,
                guild_id     BIGINT      NOT NULL,
                ended_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                created_at   TIMESTAMPTZ,
                template     TEXT        NOT NULL DEFAULT '',
                type_acti    TEXT        NOT NULL DEFAULT '',
                creator_id   TEXT        NOT NULL DEFAULT '',
                max_players  INT         NOT NULL DEFAULT 0,
                slots        JSONB       NOT NULL DEFAULT '{}',
                capacity     JSONB       NOT NULL DEFAULT '{}',
                outcome      TEXT        NOT NULL
            )
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS activity_log_guild_ended ON activity_log (guild_id, ended_at)"
        )

        # ── Index des lectures par serveur (historique BAL, erreurs, builds du site) ──
        # bal_log garde 6 mois pour tous les serveurs : /ballog, /statbal et les graphiques
        # du site filtrent par serveur puis par date (ou dernières lignes).
        await conn.execute("CREATE INDEX IF NOT EXISTS bal_log_guild_ts ON bal_log (guild_id, ts)")
        await conn.execute("CREATE INDEX IF NOT EXISTS error_log_guild_ts ON error_log (guild_id, ts)")
        await conn.execute("CREATE INDEX IF NOT EXISTS builds_guild ON builds (guild_id)")


# ── ACTIVITIES ────────────────────────────────────────────────────────────────

async def load_activities() -> dict:
    """Retourne toutes les activités sous forme {message_id: data}."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM activities")
    result = {}
    for row in rows:
        msg_id    = row["message_id"]
        slots_raw = _jloads(row["slots"])
        slots     = {
            role: [(e[0], e[1], e[2] if len(e) > 2 else "") for e in members]
            for role, members in slots_raw.items()
        }
        wl_raw   = _jloads(row["waitlist"])
        waitlist = [(e[0], e[1]) for e in wl_raw]
        created  = row["created_at"]
        if isinstance(created, str):
            created = datetime.fromisoformat(created)
        result[msg_id] = {
            "creator":            row["creator"],
            "created_at":         created,
            "template":           row["template"],
            "max_players":        row["max_players"],
            "bal":                row["bal"],
            "depart":             row["depart"],
            "tier":               row["tier"],
            "custom_description": row["custom_description"],
            "slots":              slots,
            "channel_id":         row["channel_id"],
            "guild_id":           row["guild_id"],
            "waitlist":           waitlist,
            "creator_id":         row["creator_id"] or None,
            "validation":         row["validation"],
            "pending":            _jloads(row["pending"]) or [],
            "start_at":           row["start_at"],
        }
    return result


async def save_activity(msg_id: int, data: dict) -> None:
    """Insère ou met à jour une activité."""
    slots_json = json.dumps({
        role: [list(e) for e in members]
        for role, members in data["slots"].items()
    })
    waitlist_json = json.dumps([[uid, name] for uid, name in data.get("waitlist", [])])
    created_at = data["created_at"]
    if isinstance(created_at, str):
        created_at = datetime.fromisoformat(created_at)
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO activities
                (message_id, channel_id, guild_id, creator, template, max_players, bal, created_at, slots, waitlist,
                 depart, tier, custom_description, creator_id, validation, pending, start_at)
            VALUES ($1, $2, $13, $3, $4, $5, $6, $7, $8::jsonb, $9::jsonb, $10, $11, $12, $14, $15, $16::jsonb, $17)
            ON CONFLICT (message_id) DO UPDATE SET
                channel_id          = EXCLUDED.channel_id,
                guild_id            = EXCLUDED.guild_id,
                creator             = EXCLUDED.creator,
                template            = EXCLUDED.template,
                max_players         = EXCLUDED.max_players,
                bal                 = EXCLUDED.bal,
                created_at          = EXCLUDED.created_at,
                slots               = EXCLUDED.slots,
                waitlist            = EXCLUDED.waitlist,
                depart              = EXCLUDED.depart,
                tier                = EXCLUDED.tier,
                custom_description  = EXCLUDED.custom_description,
                creator_id          = EXCLUDED.creator_id,
                validation          = EXCLUDED.validation,
                pending             = EXCLUDED.pending,
                start_at            = EXCLUDED.start_at
        """, msg_id, data["channel_id"], data["creator"], data["template"],
             data["max_players"], data["bal"], created_at, slots_json, waitlist_json,
             data.get("depart", "Libre"), data.get("tier", ""), data.get("custom_description", ""),
             data.get("guild_id", 0), data.get("creator_id") or 0, bool(data.get("validation")),
             json.dumps(data.get("pending", []), ensure_ascii=False), data.get("start_at"))


async def delete_activity(msg_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM activities WHERE message_id = $1", msg_id)


# ── BAL ───────────────────────────────────────────────────────────────────────

async def get_all_bal(guild_id: int = 0) -> dict:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT user_id, amount FROM bal WHERE guild_id = $1", guild_id)
    return {row["user_id"]: row["amount"] for row in rows}


async def get_bal(user_id: str, guild_id: int = 0) -> int:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT amount FROM bal WHERE user_id = $1 AND guild_id = $2", user_id, guild_id
        )
    return row["amount"] if row else 0


async def increment_bal(user_id: str, delta: int, guild_id: int = 0) -> int:
    """Incrémente (ou décrémente si delta < 0) le solde et retourne le nouveau total."""
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO bal (user_id, guild_id, amount) VALUES ($1, $2, $3)
            ON CONFLICT (user_id, guild_id) DO UPDATE SET amount = bal.amount + EXCLUDED.amount
            RETURNING amount
        """, user_id, guild_id, delta)
    return row["amount"]


async def increment_bal_batch(deltas: dict[str, int], guild_id: int = 0) -> dict[str, int]:
    """Incrémente plusieurs soldes en une seule transaction. Retourne {user_id: new_total}."""
    async with _pool.acquire() as conn:
        async with conn.transaction():
            results = {}
            for user_id, delta in deltas.items():
                row = await conn.fetchrow("""
                    INSERT INTO bal (user_id, guild_id, amount) VALUES ($1, $2, $3)
                    ON CONFLICT (user_id, guild_id) DO UPDATE SET amount = bal.amount + EXCLUDED.amount
                    RETURNING amount
                """, user_id, guild_id, delta)
                results[user_id] = row["amount"]
    return results


async def transfer_bal(sender_id: str, receiver_id: str, amount: int, guild_id: int = 0) -> tuple[int, int] | None:
    """Transfert atomique : débite l'expéditeur seulement s'il a assez (verrou de ligne),
    crédite le destinataire dans la même transaction. Retourne (new_sender, new_receiver),
    ou None si solde insuffisant — deux transferts simultanés ne peuvent pas dupliquer la BAL."""
    async with _pool.acquire() as conn:
        async with conn.transaction():
            new_sender = await conn.fetchval("""
                UPDATE bal SET amount = amount - $3
                WHERE user_id = $1 AND guild_id = $2 AND amount >= $3
                RETURNING amount
            """, sender_id, guild_id, amount)
            if new_sender is None:
                return None
            new_receiver = await conn.fetchval("""
                INSERT INTO bal (user_id, guild_id, amount) VALUES ($1, $2, $3)
                ON CONFLICT (user_id, guild_id) DO UPDATE SET amount = bal.amount + EXCLUDED.amount
                RETURNING amount
            """, receiver_id, guild_id, amount)
    return new_sender, new_receiver


async def withdraw_bal(user_id: str, amount: int | None, guild_id: int = 0) -> tuple[int, int]:
    """Retire min(amount, solde) — tout le solde si amount est None — en UNE requête (ligne verrouillée).
    Retourne (retiré, nouveau_total). Pas de lecture puis écriture séparées : un /transferbal ou un
    /finacti simultané n'est ni perdu ni dupliqué."""
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            WITH cur AS (
                SELECT amount FROM bal WHERE user_id = $1 AND guild_id = $2 FOR UPDATE
            )
            UPDATE bal SET amount = bal.amount - LEAST(COALESCE($3::bigint, cur.amount), cur.amount)
            FROM cur
            WHERE bal.user_id = $1 AND bal.guild_id = $2
            RETURNING LEAST(COALESCE($3::bigint, cur.amount), cur.amount) AS removed, bal.amount AS total
        """, user_id, guild_id, amount)
    return (row["removed"], row["total"]) if row else (0, 0)


async def set_bal(user_id: str, amount: int, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO bal (user_id, guild_id, amount) VALUES ($1, $2, $3)
            ON CONFLICT (user_id, guild_id) DO UPDATE SET amount = EXCLUDED.amount
        """, user_id, guild_id, amount)


# ── ACTIVITY LOG (activités terminées, lues par la page Admin du site) ────────

async def add_activity_log(row: dict) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO activity_log (guild_id, created_at, template, type_acti, creator_id, max_players,
                                      slots, capacity, outcome)
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9)
        """, row["guild_id"], row["created_at"], row["template"], row["type_acti"], row["creator_id"],
            row["max_players"], json.dumps(row["slots"], ensure_ascii=False),
            json.dumps(row["capacity"], ensure_ascii=False), row["outcome"])
        await conn.execute("DELETE FROM activity_log WHERE ended_at < NOW() - INTERVAL '6 months'")


# ── BAL LOG ───────────────────────────────────────────────────────────────────

async def append_bal_log(action: str, by: str, entries: list, template: str = "", guild_id: int = 0,
                         by_id: int | None = None) -> None:
    ts           = datetime.now(UTC)
    entries_json = json.dumps(entries, ensure_ascii=False)
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO bal_log (ts, action, by_user, entries, template, guild_id, by_user_id)"
            " VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7)",
            ts, action, by, entries_json, template, guild_id, by_id,
        )
        await conn.execute(
            "DELETE FROM bal_log WHERE ts < NOW() - INTERVAL '6 months'"
        )


async def get_silver_stats(days: int = 7, guild_id: int = 0) -> list:
    """Retourne le silver distribué (deltas positifs) par type d'action et template.
    Les actions finacti/paybal/ajustbal RAID AVA sont distinguées des autres.
    Les autres fins d'activité sont détaillées par template. Les ajustements de payout
    faits depuis le site (ajustbal) comptent avec leur signe (un retrait réduit le payout)."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT
                CASE
                    WHEN action IN ('finacti', 'paybal', 'ajustbal') AND template ILIKE '%RAID AVA%'
                        THEN action || '_raid_ava'
                    ELSE action
                END                                            AS action_key,
                CASE
                    WHEN action IN ('finacti', 'paybal', 'ajustbal') AND template ILIKE '%RAID AVA%'
                        THEN ''
                    ELSE template
                END                                            AS template_label,
                COUNT(DISTINCT id)                             AS nb_actions,
                SUM((elem->>'delta')::bigint)                  AS total_silver,
                COUNT(DISTINCT elem->>'uid')                   AS nb_joueurs
            FROM bal_log,
                 jsonb_array_elements(entries) AS elem
            WHERE ts >= NOW() - ($1 * INTERVAL '1 day')
              AND ((elem->>'delta')::bigint > 0 OR action = 'ajustbal')
              AND guild_id = $2
            GROUP BY action_key, template_label
            ORDER BY total_silver DESC
        """, days, guild_id)
    return [
        {
            "action":       r["action_key"],
            "template":     r["template_label"],
            "nb_actions":   r["nb_actions"],
            "total_silver": r["total_silver"],
            "nb_joueurs":   r["nb_joueurs"],
        }
        for r in rows
    ]


async def get_bal_log(action: str | None = None, guild_id: int = 0) -> list:
    async with _pool.acquire() as conn:
        if action:
            rows = await conn.fetch(
                "SELECT ts, action, by_user, entries, template FROM bal_log WHERE action = $1 AND guild_id = $2 ORDER BY id DESC LIMIT 1000",
                action, guild_id,
            )
        else:
            rows = await conn.fetch(
                "SELECT ts, action, by_user, entries, template FROM bal_log WHERE guild_id = $1 ORDER BY id DESC LIMIT 1000",
                guild_id,
            )
    return [
        {
            "ts":      row["ts"].strftime("%Y-%m-%dT%H:%M:%S"),
            "action":  row["action"],
            "by":      row["by_user"],
            "entries": _jloads(row["entries"]),
            "template": row["template"] or "",
        }
        for row in rows
    ]


# ── CUSTOM TEMPLATES ──────────────────────────────────────────────────────────

async def get_custom_templates() -> dict[int, dict]:
    """Retourne {guild_id: {template_name: data}}."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT name, guild_id, data FROM custom_templates")
    result: dict[int, dict] = {}
    for row in rows:
        result.setdefault(row["guild_id"], {})[row["name"]] = _jloads(row["data"])
    return result


async def save_custom_template(name: str, data: dict, guild_id: int = 0) -> None:
    data_json = json.dumps(data, ensure_ascii=False)
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO custom_templates (name, guild_id, data) VALUES ($1, $2, $3::jsonb)
            ON CONFLICT (name, guild_id) DO UPDATE SET data = EXCLUDED.data
        """, name, guild_id, data_json)


async def delete_custom_template(name: str, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM custom_templates WHERE name = $1 AND guild_id = $2", name, guild_id)


# ── SETTINGS ──────────────────────────────────────────────────────────────────

async def get_image_overrides() -> dict[int, dict]:
    """Retourne {guild_id: {template_name: url}}."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM settings WHERE key LIKE 'img:%'")
    result: dict[int, dict] = {}
    for row in rows:
        _, guild_id_str, name = row["key"].split(":", 2)
        result.setdefault(int(guild_id_str), {})[name] = row["value"]
    return result


async def get_is_alerted(user_id: str, guild_id: int = 0) -> bool:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT is_alerted FROM bal WHERE user_id = $1 AND guild_id = $2", user_id, guild_id
        )
    return row["is_alerted"] if row else False


async def set_is_alerted(user_id: str, value: bool, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO bal (user_id, guild_id, amount, is_alerted) VALUES ($1, $2, 0, $3)
            ON CONFLICT (user_id, guild_id) DO UPDATE SET is_alerted = EXCLUDED.is_alerted
        """, user_id, guild_id, value)


async def set_image_override(template_name: str, url: str, guild_id: int = 0) -> None:
    await set_setting(f"img:{guild_id}:{template_name}", url)


async def get_description_overrides() -> dict[int, dict]:
    """Retourne {guild_id: {template_name: description}}."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM settings WHERE key LIKE 'desc:%'")
    result: dict[int, dict] = {}
    for row in rows:
        _, guild_id_str, name = row["key"].split(":", 2)
        result.setdefault(int(guild_id_str), {})[name] = row["value"]
    return result


async def set_description_override(template_name: str, desc: str, guild_id: int = 0) -> None:
    await set_setting(f"desc:{guild_id}:{template_name}", desc)


async def get_setting(key: str, default: str = "") -> str:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT value FROM settings WHERE key = $1", key)
    return row["value"] if row else default


async def set_setting(key: str, value: str) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO settings (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, key, value)


async def get_bal_rate(guild_id: int) -> int:
    val = await get_setting(f"bal_rate:{guild_id}", str(DEFAULT_BAL_RATE))
    return int(val)


async def set_bal_rate(guild_id: int, rate: int) -> None:
    await set_setting(f"bal_rate:{guild_id}", str(rate))


async def get_recap_channel(guild_id: int) -> int | None:
    val = await get_setting(f"recap_channel:{guild_id}", "")
    return int(val) if val else None


async def set_recap_channel(guild_id: int, channel_id: int | None) -> None:
    await set_setting(f"recap_channel:{guild_id}", str(channel_id) if channel_id else "")


# Vérif guilde : nom de la guilde Albion attendue (vide = désactivée)
async def get_albion_guild(guild_id: int) -> str | None:
    return await get_setting(f"albion_guild:{guild_id}", "") or None


async def set_albion_guild(guild_id: int, name: str | None) -> None:
    await set_setting(f"albion_guild:{guild_id}", name or "")


# Auto-rename « [Guilde IG] Pseudo »
async def get_auto_rename(guild_id: int) -> bool:
    return await get_setting(f"auto_rename:{guild_id}", "") == "1"


async def set_auto_rename(guild_id: int, enabled: bool) -> None:
    await set_setting(f"auto_rename:{guild_id}", "1" if enabled else "")


# Nombre de caractères de la guilde gardés dans le tag (vide = défaut albion_api.TAG_LEN_DEFAULT)
async def get_rename_tag_len(guild_id: int) -> int | None:
    val = await get_setting(f"rename_tag_len:{guild_id}", "")
    return int(val) if val.isdigit() else None


async def set_rename_tag_len(guild_id: int, n: int) -> None:
    await set_setting(f"rename_tag_len:{guild_id}", str(n))


# ── PLAYER PROFILES ───────────────────────────────────────────────────────────

async def get_player_profile(user_id: str, guild_id: int = 0) -> dict | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM player_profiles WHERE user_id = $1 AND guild_id = $2", user_id, guild_id
        )
    if not row:
        return None
    return {
        "user_id":          row["user_id"],
        "ig_name":          row["ig_name"],
        "initial_pve_fame": row["initial_pve_fame"],
        "initial_pvp_fame": row["initial_pvp_fame"],
        "joined_at":        row["joined_at"],
        "acti_count":       row["acti_count"],
        "recruitment_info": row["recruitment_info"],
        "is_membre":        row["is_membre"],
        "current_pve_fame": row["current_pve_fame"],
        "current_pvp_fame": row["current_pvp_fame"],
        "fame_updated_at":  row["fame_updated_at"],
    }


async def save_player_profile(user_id: str, ig_name: str, initial_pve: int, initial_pvp: int, recruitment_info: str = "", is_membre: bool = False, guild_id: int = 0) -> None:
    joined_at = datetime.now(UTC)
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO player_profiles (user_id, guild_id, ig_name, initial_pve_fame, initial_pvp_fame, joined_at, recruitment_info, is_membre)
            VALUES ($1, $8, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (user_id, guild_id) DO UPDATE SET
                ig_name          = EXCLUDED.ig_name,
                initial_pve_fame = EXCLUDED.initial_pve_fame,
                initial_pvp_fame = EXCLUDED.initial_pvp_fame,
                joined_at        = EXCLUDED.joined_at,
                recruitment_info = EXCLUDED.recruitment_info,
                is_membre        = EXCLUDED.is_membre
        """, user_id, ig_name, initial_pve, initial_pvp, joined_at, recruitment_info, is_membre, guild_id)


async def set_player_ig_name(user_id: str, guild_id: int, ig_name: str, pve: int, pvp: int) -> None:
    """Correction du pseudo IG par le staff (/registeradmin) : nouveau personnage → fame de départ,
    fame actuelle et référence de la semaine repartent de celle de ce pseudo ; date d'arrivée,
    statut et candidature gardés. (current_*_fame sont NOT NULL : jamais NULL ici.)"""
    async with _pool.acquire() as conn:
        await conn.execute("""
            UPDATE player_profiles
            SET ig_name = $3, initial_pve_fame = $4, initial_pvp_fame = $5,
                current_pve_fame = $4, current_pvp_fame = $5, fame_updated_at = $6,
                weekly_pve_fame = $4, weekly_pvp_fame = $5
            WHERE user_id = $1 AND guild_id = $2
        """, user_id, guild_id, ig_name, pve, pvp, datetime.now(UTC))


async def get_pending_new_players(min_days: int = 14, guild_id: int = 0) -> list[dict]:
    """Nouveaux joueurs (is_membre=FALSE) présents depuis plus de min_days jours."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT user_id, ig_name, joined_at FROM player_profiles
            WHERE is_membre = FALSE
              AND joined_at IS NOT NULL
              AND joined_at <= NOW() - ($1 * INTERVAL '1 day')
              AND guild_id = $2
            ORDER BY joined_at ASC
        """, min_days, guild_id)
    return [{"user_id": r["user_id"], "ig_name": r["ig_name"], "joined_at": r["joined_at"]} for r in rows]


async def get_known_ig_names(guild_id: int, user_ids: list[str]) -> dict[str, str]:
    """Pseudo IG de chaque membre : profil de ce serveur en priorité, sinon celui d'un
    autre serveur (exception voulue au filtre guild_id : sert à l'auto-rename
    des joueurs déjà connus du bot qui n'ont pas fait /register ici)."""
    if not user_ids:
        return {}
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT DISTINCT ON (user_id) user_id, ig_name
               FROM player_profiles
               WHERE user_id = ANY($2::text[]) AND COALESCE(ig_name, '') <> ''
               ORDER BY user_id, (guild_id = $1) DESC, fame_updated_at DESC NULLS LAST""",
            guild_id, user_ids,
        )
    return {r["user_id"]: r["ig_name"] for r in rows}


async def get_all_profiles(guild_id: int = 0) -> list[dict]:
    """Retourne tous les profils recrutés."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT user_id, ig_name, joined_at, is_membre,
                      initial_pve_fame, initial_pvp_fame,
                      current_pve_fame, current_pvp_fame,
                      weekly_pve_fame, weekly_pvp_fame
               FROM player_profiles WHERE guild_id = $1""",
            guild_id,
        )
    return [
        {
            "user_id":          r["user_id"],
            "ig_name":          r["ig_name"],
            "joined_at":        r["joined_at"],
            "is_membre":        r["is_membre"],
            "initial_pve_fame": r["initial_pve_fame"],
            "initial_pvp_fame": r["initial_pvp_fame"],
            "current_pve_fame": r["current_pve_fame"],
            "current_pvp_fame": r["current_pvp_fame"],
            "weekly_pve_fame":  r["weekly_pve_fame"],
            "weekly_pvp_fame":  r["weekly_pvp_fame"],
        }
        for r in rows
    ]


async def set_player_is_membre(user_id: str, value: bool, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE player_profiles SET is_membre = $2 WHERE user_id = $1 AND guild_id = $3",
            user_id, value, guild_id,
        )


async def update_player_igname(user_id: str, ig_name: str, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE player_profiles SET ig_name = $2 WHERE user_id = $1 AND guild_id = $3",
            user_id, ig_name, guild_id,
        )


async def update_player_fame(user_id: str, ig_name: str, pve: int, pvp: int, guild_id: int = 0) -> None:
    updated_at = datetime.now(UTC)
    async with _pool.acquire() as conn:
        await conn.execute("""
            UPDATE player_profiles
            SET ig_name = $2, current_pve_fame = $3, current_pvp_fame = $4, fame_updated_at = $5,
                weekly_pve_fame = COALESCE(weekly_pve_fame, $3),
                weekly_pvp_fame = COALESCE(weekly_pvp_fame, $4)
            WHERE user_id = $1 AND guild_id = $6
        """, user_id, ig_name, pve, pvp, updated_at, guild_id)


async def reset_weekly_fame_snapshots(guild_id: int) -> None:
    """Chaque lundi : capture la fame actuelle comme baseline hebdomadaire."""
    async with _pool.acquire() as conn:
        await conn.execute("""
            UPDATE player_profiles
            SET weekly_pve_fame = current_pve_fame, weekly_pvp_fame = current_pvp_fame
            WHERE guild_id = $1 AND current_pve_fame IS NOT NULL AND current_pvp_fame IS NOT NULL
        """, guild_id)


async def postpone_player_check(user_id: str, days: int = 7, guild_id: int = 0) -> None:
    """Repousse le suivi d'un joueur de `days` jours en décalant joined_at."""
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE player_profiles SET joined_at = joined_at + ($2 * INTERVAL '1 day') WHERE user_id = $1 AND guild_id = $3",
            user_id, days, guild_id,
        )


async def delete_player_profile(user_id: str, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM player_profiles WHERE user_id = $1 AND guild_id = $2", user_id, guild_id)


async def save_recruitment_ticket(user_id: str, channel_id: int, guild_id: int = 0) -> None:
    ts = datetime.now(UTC)
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO recruitment_tickets (user_id, guild_id, thread_id, created_at)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (user_id, guild_id) DO UPDATE SET thread_id = EXCLUDED.thread_id, created_at = EXCLUDED.created_at
        """, user_id, guild_id, channel_id, ts)


async def get_recruitment_ticket(user_id: str, guild_id: int = 0) -> int | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT thread_id FROM recruitment_tickets WHERE user_id = $1 AND guild_id = $2", user_id, guild_id
        )
    return row["thread_id"] if row else None


async def delete_recruitment_ticket(user_id: str, guild_id: int = 0) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM recruitment_tickets WHERE user_id = $1 AND guild_id = $2", user_id, guild_id)


async def delete_recruitment_ticket_by_channel(channel_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM recruitment_tickets WHERE thread_id = $1", channel_id)


async def get_recruitment_ticket_user(channel_id: int) -> str | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT user_id FROM recruitment_tickets WHERE thread_id = $1", channel_id)
    return row["user_id"] if row else None


# ── CONFIG RECRUTEMENT PAR SERVEUR ─────────────────────────────────────────────

async def get_recruitment_config(guild_id: int) -> dict | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM recruitment_config WHERE guild_id = $1", guild_id)
    if not row:
        return None
    return {
        "rules_channel_id":    row["rules_channel_id"],
        "category_id":         row["category_id"],
        "recruitment_role_id": row["recruitment_role_id"],
        "candidat_role_id":    row["candidat_role_id"],
        "validated_role_id":   row["validated_role_id"],
        "membre_role_id":      row["membre_role_id"],
        "absent_role_id":      row["absent_role_id"],
    }


async def get_all_membre_role_ids() -> dict[int, int]:
    """guild_id → rôle Membre choisi dans /config (pour is_membre)."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT guild_id, membre_role_id FROM recruitment_config WHERE membre_role_id IS NOT NULL"
        )
    return {r["guild_id"]: r["membre_role_id"] for r in rows}


async def set_recap_role(guild_id: int, field: str, role_id: int | None) -> None:
    """Met à jour un rôle du récap (recruitment_role_id, membre_role_id, absent_role_id)."""
    allowed = {"recruitment_role_id", "membre_role_id", "absent_role_id"}
    if field not in allowed:
        raise ValueError(f"Champ inconnu : {field}")
    async with _pool.acquire() as conn:
        await conn.execute(f"""
            INSERT INTO recruitment_config (guild_id, {field})
            VALUES ($1, $2)
            ON CONFLICT (guild_id) DO UPDATE SET {field} = EXCLUDED.{field}
        """, guild_id, role_id)


async def set_recruitment_validated_role(guild_id: int, role_id: int | None) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO recruitment_config (guild_id, validated_role_id)
            VALUES ($1, $2)
            ON CONFLICT (guild_id) DO UPDATE SET validated_role_id = EXCLUDED.validated_role_id
        """, guild_id, role_id)


async def set_recruitment_config(
    guild_id: int,
    rules_channel_id: int,
    recruitment_role_id: int,
    candidat_role_id: int,
    category_id: int | None = None,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO recruitment_config (guild_id, rules_channel_id, category_id, recruitment_role_id, candidat_role_id)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (guild_id) DO UPDATE SET
                rules_channel_id     = EXCLUDED.rules_channel_id,
                category_id          = EXCLUDED.category_id,
                recruitment_role_id  = EXCLUDED.recruitment_role_id,
                candidat_role_id     = EXCLUDED.candidat_role_id
        """, guild_id, rules_channel_id, category_id, recruitment_role_id, candidat_role_id)


async def increment_acti_count(user_ids: list[str], guild_id: int = 0) -> None:
    now = datetime.now(UTC)
    async with _pool.acquire() as conn:
        async with conn.transaction():
            for user_id in user_ids:
                await conn.execute("""
                    INSERT INTO player_profiles (user_id, guild_id, acti_count, last_acti_at)
                    VALUES ($1, $3, 1, $2)
                    ON CONFLICT (user_id, guild_id) DO UPDATE
                        SET acti_count   = player_profiles.acti_count + 1,
                            last_acti_at = $2
                """, user_id, now, guild_id)


async def get_inactive_member_ids(days: int, guild_id: int = 0) -> set[str]:
    """Retourne les user_ids n'ayant pas participé à une activité depuis N jours."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT user_id FROM player_profiles
            WHERE guild_id = $2
              AND (last_acti_at IS NULL OR last_acti_at < NOW() - ($1 * INTERVAL '1 day'))
        """, days, guild_id)
    return {r["user_id"] for r in rows}


# ── SALONS VOCAUX TEMPORAIRES ──────────────────────────────────────────────────

async def get_voice_hubs(guild_id: int) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM voice_hubs WHERE guild_id = $1", guild_id)
    return [
        {
            "channel_id":    r["channel_id"],
            "guild_id":      r["guild_id"],
            "category_id":   r["category_id"],
            "name_template": r["name_template"],
            "user_limit":    r["user_limit"],
        }
        for r in rows
    ]


async def get_all_voice_hubs() -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM voice_hubs")
    return [
        {
            "channel_id":    r["channel_id"],
            "guild_id":      r["guild_id"],
            "category_id":   r["category_id"],
            "name_template": r["name_template"],
            "user_limit":    r["user_limit"],
        }
        for r in rows
    ]


async def add_voice_hub(
    channel_id: int, guild_id: int, category_id: int | None,
    name_template: str = "🔊 {pseudo}", user_limit: int = 0,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO voice_hubs (channel_id, guild_id, category_id, name_template, user_limit)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (channel_id) DO UPDATE SET
                category_id   = EXCLUDED.category_id,
                name_template = EXCLUDED.name_template,
                user_limit    = EXCLUDED.user_limit
        """, channel_id, guild_id, category_id, name_template, user_limit)


async def update_voice_hub(channel_id: int, name_template: str, user_limit: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE voice_hubs SET name_template = $2, user_limit = $3 WHERE channel_id = $1",
            channel_id, name_template, user_limit,
        )


async def delete_voice_hub(channel_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM voice_hubs WHERE channel_id = $1", channel_id)


async def add_temp_voice_channel(channel_id: int, guild_id: int, owner_id: int, hub_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO temp_voice_channels (channel_id, guild_id, owner_id, hub_id)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (channel_id) DO NOTHING
        """, channel_id, guild_id, owner_id, hub_id)


async def get_all_temp_voice_channels() -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM temp_voice_channels")
    return [
        {"channel_id": r["channel_id"], "guild_id": r["guild_id"], "owner_id": r["owner_id"], "hub_id": r["hub_id"]}
        for r in rows
    ]


async def delete_temp_voice_channel(channel_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM temp_voice_channels WHERE channel_id = $1", channel_id)


# ── MESSAGES DE RÔLES AUTO-ATTRIBUABLES ────────────────────────────────────────

async def get_self_role_menus(guild_id: int) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM self_role_menus WHERE guild_id = $1", guild_id)
    return [
        {"message_id": r["message_id"], "channel_id": r["channel_id"], "guild_id": r["guild_id"], "roles": _jloads(r["roles"])}
        for r in rows
    ]


async def get_all_self_role_menus() -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM self_role_menus")
    return [
        {"message_id": r["message_id"], "channel_id": r["channel_id"], "guild_id": r["guild_id"], "roles": _jloads(r["roles"])}
        for r in rows
    ]


async def add_self_role_menu(message_id: int, channel_id: int, guild_id: int, roles: list[dict]) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO self_role_menus (message_id, channel_id, guild_id, roles)
            VALUES ($1, $2, $3, $4::jsonb)
            ON CONFLICT (message_id) DO UPDATE SET roles = EXCLUDED.roles
        """, message_id, channel_id, guild_id, json.dumps(roles))


async def delete_self_role_menu(message_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM self_role_menus WHERE message_id = $1", message_id)


# ── SALON D'ANNONCES DES MISES À JOUR ──────────────────────────────────────────

async def get_update_announce_config(guild_id: int) -> dict | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM update_announce_config WHERE guild_id = $1", guild_id)
    if not row:
        return None
    return {"guild_id": row["guild_id"], "channel_id": row["channel_id"], "last_version": row["last_version"]}


async def get_all_update_announce_configs() -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM update_announce_config")
    return [
        {"guild_id": r["guild_id"], "channel_id": r["channel_id"], "last_version": r["last_version"]}
        for r in rows
    ]


async def set_update_announce_channel(guild_id: int, channel_id: int, last_version: str | None = None) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO update_announce_config (guild_id, channel_id, last_version)
            VALUES ($1, $2, $3)
            ON CONFLICT (guild_id) DO UPDATE SET channel_id = EXCLUDED.channel_id, last_version = EXCLUDED.last_version
        """, guild_id, channel_id, last_version)


async def set_update_announce_last_version(guild_id: int, version: str) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE update_announce_config SET last_version = $2 WHERE guild_id = $1", guild_id, version
        )


async def delete_update_announce_config(guild_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM update_announce_config WHERE guild_id = $1", guild_id)


# ── JOURNAL DES ERREURS DE COMMANDES SLASH ──────────────────────────────────────

async def add_error_log(
    command: str, error_type: str, error_message: str, traceback_str: str,
    guild_id: int | None = None, user_id: str | None = None,
) -> int:
    """Enregistre l'erreur et renvoie son id."""
    ts = datetime.now(UTC)
    async with _pool.acquire() as conn:
        error_id = await conn.fetchval("""
            INSERT INTO error_log (ts, guild_id, command, user_id, error_type, error_message, traceback)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING id
        """, ts, guild_id, command, user_id, error_type, error_message[:2000], traceback_str[:4000])
        await conn.execute("DELETE FROM error_log WHERE ts < NOW() - INTERVAL '30 days'")
    return error_id


async def get_error_log_by_id(error_id: int, guild_id: int | None = None) -> dict | None:
    query, params = "SELECT * FROM error_log WHERE id = $1", [error_id]
    if guild_id is not None:
        params.append(guild_id)
        query += " AND guild_id = $2"
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(query, *params)
    if not row:
        return None
    return {
        "id":            row["id"],
        "ts":            row["ts"],
        "guild_id":      row["guild_id"],
        "command":       row["command"],
        "user_id":       row["user_id"],
        "error_type":    row["error_type"],
        "error_message": row["error_message"],
        "traceback":     row["traceback"],
        "is_fixed":      row["is_fixed"],
        "github_issue":  row["github_issue"],
    }


async def get_error_logs(guild_id: int | None = None, command: str | None = None, limit: int = 200) -> list[dict]:
    query  = "SELECT * FROM error_log"
    clauses, params = [], []
    if guild_id is not None:
        params.append(guild_id)
        clauses.append(f"guild_id = ${len(params)}")
    if command:
        params.append(command)
        clauses.append(f"command = ${len(params)}")
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    params.append(limit)
    query += f" ORDER BY id DESC LIMIT ${len(params)}"

    async with _pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [
        {
            "id":            r["id"],
            "ts":            r["ts"],
            "guild_id":      r["guild_id"],
            "command":       r["command"],
            "user_id":       r["user_id"],
            "error_type":    r["error_type"],
            "error_message": r["error_message"],
            "traceback":     r["traceback"],
            "is_fixed":      r["is_fixed"],
            "github_issue":  r["github_issue"],
        }
        for r in rows
    ]


# ── ISSUES GITHUB DES ERREURS (Service/github_issues.py) ─────────────────────────
# Volontairement sans filtre par serveur : une issue = un bug du code, quel que soit
# le serveur où il s'est produit (seul le propriétaire du bot voit le dépôt).

async def get_latest_error_issue(command: str, error_type: str) -> dict | None:
    """Dernière issue de ce bug (commande + type d'erreur), ouverte ou non : {issue_number, closed_at}."""
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT issue_number, closed_at FROM error_issues
            WHERE command = $1 AND error_type = $2
            ORDER BY created_at DESC LIMIT 1
        """, command, error_type)
    return dict(row) if row else None


async def add_error_issue(issue_number: int, command: str, error_type: str, error_id: int) -> None:
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("""
                INSERT INTO error_issues (issue_number, command, error_type, created_at)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (issue_number) DO NOTHING
            """, issue_number, command, error_type, datetime.now(UTC))
            await conn.execute("UPDATE error_log SET github_issue = $1 WHERE id = $2", issue_number, error_id)


async def set_error_issue(error_id: int, issue_number: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE error_log SET github_issue = $1 WHERE id = $2", issue_number, error_id)


async def get_open_error_issues() -> list[int]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT issue_number FROM error_issues WHERE closed_at IS NULL")
    return [r["issue_number"] for r in rows]


async def close_error_issue(issue_number: int, closed_at: datetime) -> None:
    """Issue fermée : ses erreurs antérieures à la fermeture passent en corrigées."""
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE error_issues SET closed_at = $2 WHERE issue_number = $1", issue_number, closed_at
            )
            await conn.execute(
                "UPDATE error_log SET is_fixed = TRUE WHERE github_issue = $1 AND ts <= $2", issue_number, closed_at
            )


# ── MESSAGES BIENVENUE / AU REVOIR ─────────────────────────────────────────────

async def get_member_events_config(guild_id: int) -> dict | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM member_events_config WHERE guild_id = $1", guild_id)
    if not row:
        return None
    return {
        "welcome_channel_id": row["welcome_channel_id"],
        "welcome_message":    row["welcome_message"],
        "welcome_image":      row["welcome_image"],
        "goodbye_channel_id": row["goodbye_channel_id"],
        "goodbye_message":    row["goodbye_message"],
        "default_role_id":    row["default_role_id"],
    }


async def get_all_member_events_configs() -> dict[int, dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM member_events_config")
    return {
        r["guild_id"]: {
            "welcome_channel_id": r["welcome_channel_id"],
            "welcome_message":    r["welcome_message"],
            "welcome_image":      r["welcome_image"],
            "goodbye_channel_id": r["goodbye_channel_id"],
            "goodbye_message":    r["goodbye_message"],
            "default_role_id":    r["default_role_id"],
        }
        for r in rows
    }


async def set_welcome_config(guild_id: int, channel_id: int | None, message: str | None, image: str | None = None) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO member_events_config (guild_id, welcome_channel_id, welcome_message, welcome_image)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (guild_id) DO UPDATE SET
                welcome_channel_id = EXCLUDED.welcome_channel_id,
                welcome_message    = EXCLUDED.welcome_message,
                welcome_image      = EXCLUDED.welcome_image
        """, guild_id, channel_id, message, image)


async def set_goodbye_config(guild_id: int, channel_id: int | None, message: str | None) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO member_events_config (guild_id, goodbye_channel_id, goodbye_message)
            VALUES ($1, $2, $3)
            ON CONFLICT (guild_id) DO UPDATE SET
                goodbye_channel_id = EXCLUDED.goodbye_channel_id,
                goodbye_message    = EXCLUDED.goodbye_message
        """, guild_id, channel_id, message)


async def set_default_role(guild_id: int, role_id: int | None) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO member_events_config (guild_id, default_role_id)
            VALUES ($1, $2)
            ON CONFLICT (guild_id) DO UPDATE SET default_role_id = EXCLUDED.default_role_id
        """, guild_id, role_id)


# ── LOCATIONS ─────────────────────────────────────────────────────────────────

async def create_location(guild_id: int, user_id: str, user_name: str, arme: str, caution: int = 0) -> int:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO locations (guild_id, user_id, user_name, arme, caution)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
        """, guild_id, user_id, user_name, arme, caution)
    return row["id"]


async def increment_active_locations() -> int:
    """Incrémente jours_ecoules pour toutes les locations actives sauf celles créées aujourd'hui (Paris).
    Retourne le nombre de locations incrémentées."""
    async with _pool.acquire() as conn:
        result = await conn.execute("""
            UPDATE locations
            SET jours_ecoules = jours_ecoules + 1
            WHERE is_closed = FALSE
              AND (started_at AT TIME ZONE 'Europe/Paris')::date
                  < (NOW() AT TIME ZONE 'Europe/Paris')::date
        """)
    # asyncpg retourne "UPDATE N"
    return int(result.split()[-1])


async def get_active_locations(guild_id: int) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM locations WHERE guild_id = $1 AND is_closed = FALSE ORDER BY started_at ASC",
            guild_id,
        )
    return [dict(r) for r in rows]


async def get_location_by_id(location_id: int, guild_id: int) -> dict | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM locations WHERE id = $1 AND guild_id = $2",
            location_id, guild_id,
        )
    return dict(row) if row else None


async def close_location(location_id: int) -> None:
    now = datetime.now(UTC)
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE locations SET is_closed = TRUE, closed_at = $2 WHERE id = $1",
            location_id, now,
        )


# ── BIBLIOTHÈQUE DE BUILDS (site web) ───────────────────────────────────────────

async def get_builds(guild_id: int, role: str | None = None, type_acti: str | None = None) -> list[dict]:
    query, params = "SELECT * FROM builds WHERE guild_id = $1", [guild_id]
    if role:
        params.append(role)
        query += f" AND role = ${len(params)}"
    if type_acti:
        params.append(type_acti)
        query += f" AND type_acti = ${len(params)}"
    query += " ORDER BY role, name"
    async with _pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [dict(r) for r in rows]


async def get_builds_by_ids(build_ids: list[int], guild_id: int) -> dict[int, dict]:
    """{id: build} pour les builds d'une compo (un seul aller-retour)."""
    if not build_ids:
        return {}
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM builds WHERE guild_id = $1 AND id = ANY($2::int[])", guild_id, list(build_ids)
        )
    return {row["id"]: dict(row) for row in rows}


async def add_build(
    guild_id: int, name: str, role: str, type_acti: str, weapon: str, notes: str, image: str,
    created_by: str, created_by_name: str,
) -> int:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO builds (guild_id, name, role, type_acti, weapon, notes, image, created_by, created_by_name)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            RETURNING id
        """, guild_id, name, role, type_acti, weapon, notes, image, created_by, created_by_name)
    return row["id"]


async def update_build(
    build_id: int, guild_id: int, name: str, role: str, type_acti: str, weapon: str, notes: str, image: str,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("""
            UPDATE builds SET name = $3, role = $4, type_acti = $5, weapon = $6, notes = $7, image = $8
            WHERE id = $1 AND guild_id = $2
        """, build_id, guild_id, name, role, type_acti, weapon, notes, image)


async def delete_build(build_id: int, guild_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM builds WHERE id = $1 AND guild_id = $2", build_id, guild_id)


# ── RÔLE STAFF DU SITE WEB ───────────────────────────────────────────────────────

async def get_web_staff_role(guild_id: int) -> int | None:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT staff_role_id FROM web_staff_config WHERE guild_id = $1", guild_id)
    return row["staff_role_id"] if row else None


async def set_web_staff_role(guild_id: int, role_id: int | None) -> None:
    async with _pool.acquire() as conn:
        if role_id is None:
            await conn.execute("DELETE FROM web_staff_config WHERE guild_id = $1", guild_id)
        else:
            await conn.execute("""
                INSERT INTO web_staff_config (guild_id, staff_role_id) VALUES ($1, $2)
                ON CONFLICT (guild_id) DO UPDATE SET staff_role_id = EXCLUDED.staff_role_id
            """, guild_id, role_id)


# ── ADMINS DU SITE WEB ──────────────────────────────────────────────────────────

async def get_web_admins(guild_id: int) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, added_by, added_at FROM web_admins WHERE guild_id = $1 ORDER BY added_at",
            guild_id,
        )
    return [dict(r) for r in rows]


async def add_web_admin(guild_id: int, user_id: int, added_by: int) -> bool:
    """Retourne False si l'utilisateur était déjà admin du site sur ce serveur."""
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO web_admins (guild_id, user_id, added_by) VALUES ($1, $2, $3)
            ON CONFLICT (guild_id, user_id) DO NOTHING
            RETURNING user_id
        """, guild_id, user_id, added_by)
    return row is not None


async def remove_web_admin(guild_id: int, user_id: int) -> bool:
    """Retourne False si l'utilisateur n'était pas admin du site sur ce serveur."""
    async with _pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM web_admins WHERE guild_id = $1 AND user_id = $2", guild_id, user_id
        )
    return result != "DELETE 0"
