"""Append-only domain schema and transactional upgrade from the first PNG build."""
VERSION = 17
WORK_TABLE = """
CREATE TABLE work_orders_next (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
 base_version_id TEXT REFERENCES versions(id), method TEXT NOT NULL, params TEXT NOT NULL,
 state TEXT NOT NULL CHECK (state IN
 ('queued','running','ready','failed','stopped','paused','waiting_approval','acceptance_unknown','interrupted')),
 attempt INTEGER NOT NULL DEFAULT 0, error_code TEXT, error_message TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 plan_rev INTEGER NOT NULL DEFAULT 1, epoch INTEGER NOT NULL DEFAULT 0,
 connection_id TEXT, connection_rev INTEGER, refs TEXT NOT NULL DEFAULT '[]',
 scope TEXT NOT NULL DEFAULT 'default', origin_turn TEXT
);
"""
DOMAIN = """
CREATE TABLE IF NOT EXISTS connections (
 id TEXT PRIMARY KEY, config_version INTEGER NOT NULL, kind TEXT NOT NULL,
 name TEXT NOT NULL, base_url TEXT NOT NULL, model TEXT NOT NULL, protocol TEXT NOT NULL,
 credential_ref TEXT NOT NULL, defaults TEXT NOT NULL DEFAULT '{}',
 is_default INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'configured',
 checked_at TEXT, capabilities TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS connection_default ON connections(kind) WHERE is_default=1;
CREATE TABLE IF NOT EXISTS connection_versions (
 connection_id TEXT NOT NULL REFERENCES connections(id), rev INTEGER NOT NULL,
 config TEXT NOT NULL, PRIMARY KEY(connection_id,rev)
);
CREATE TABLE IF NOT EXISTS conversations (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
 title TEXT NOT NULL, head_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
 id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
 parent_id TEXT REFERENCES messages(id), role TEXT NOT NULL, text TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'complete', refs TEXT NOT NULL DEFAULT '[]',
 turn_id TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS message_conversation ON messages(conversation_id,created_at);
CREATE TABLE IF NOT EXISTS chat_turns (
 id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
 message_id TEXT NOT NULL REFERENCES messages(id), assistant_id TEXT,
 mode TEXT NOT NULL, state TEXT NOT NULL, error TEXT,
 connection_id TEXT, connection_rev INTEGER, attempt INTEGER NOT NULL DEFAULT 0,
 epoch INTEGER NOT NULL DEFAULT 0, context TEXT NOT NULL, receipt TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_specs (
 project_id TEXT NOT NULL REFERENCES projects(id), rev INTEGER NOT NULL,
 text TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,rev)
);
CREATE TABLE IF NOT EXISTS reference_items (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
 version_id TEXT NOT NULL REFERENCES versions(id), purpose TEXT NOT NULL, note TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version_metadata (
 version_id TEXT PRIMARY KEY REFERENCES versions(id), kind TEXT NOT NULL DEFAULT 'image',
 detail TEXT NOT NULL DEFAULT '{}', files TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS external_requests (
 id TEXT PRIMARY KEY, work_id TEXT REFERENCES work_orders(id), turn_id TEXT REFERENCES chat_turns(id),
 connection_id TEXT NOT NULL, connection_rev INTEGER NOT NULL, operation TEXT NOT NULL,
 request_hash TEXT NOT NULL, client_key TEXT NOT NULL UNIQUE, provider_id TEXT,
 state TEXT NOT NULL, approved TEXT NOT NULL, receipt TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
 id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id), verdict TEXT NOT NULL,
 note TEXT NOT NULL, region TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_intents (
 id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES work_orders(id), seen_plan_rev INTEGER NOT NULL,
 kind TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_limits (
 project_id TEXT PRIMARY KEY REFERENCES projects(id), max_requests INTEGER DEFAULT NULL CHECK(max_requests IS NULL OR max_requests>=0),
 reserved INTEGER NOT NULL DEFAULT 0, settled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS version_slots (
 version_id TEXT PRIMARY KEY REFERENCES versions(id), object_key TEXT NOT NULL,
 slot TEXT NOT NULL, spec TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS method_publications (
 id TEXT NOT NULL, rev INTEGER NOT NULL, detail TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, PRIMARY KEY(id,rev)
);
CREATE TABLE IF NOT EXISTS manifests (
 id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id), kind TEXT NOT NULL,
 blob TEXT NOT NULL, bytes INTEGER NOT NULL, created_at TEXT NOT NULL
);
"""


def upgrade(db, version):
    if version == 1:
        db.execute("PRAGMA foreign_keys=OFF")
        # executescript controls one atomic transaction and does not alter any
        # media. Existing IDs, results and command responses remain unchanged.
        db.executescript(
            "BEGIN IMMEDIATE;\n" + WORK_TABLE
            + """INSERT INTO work_orders_next
              (id,project_id,base_version_id,method,params,state,attempt,error_code,error_message,created_at,updated_at)
              SELECT id,project_id,base_version_id,method,params,state,attempt,error_code,error_message,created_at,updated_at
              FROM work_orders;
              DROP TABLE work_orders;
              ALTER TABLE work_orders_next RENAME TO work_orders;
              CREATE INDEX work_state ON work_orders(state,created_at);
            """ + DOMAIN + "PRAGMA user_version=2; COMMIT;"
        )
        db.execute("PRAGMA foreign_keys=ON")
        version = 2
    if version == 2:
        db.executescript(
            "BEGIN IMMEDIATE;\nALTER TABLE chat_turns ADD COLUMN queue_rank INTEGER NOT NULL DEFAULT 0;\n"
            "PRAGMA user_version=3; COMMIT;"
        )
        version = 3
    if version == 3:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS agent_steps (
          turn_id TEXT NOT NULL REFERENCES chat_turns(id), step_no INTEGER NOT NULL,
          response_blob TEXT NOT NULL, outputs TEXT NOT NULL DEFAULT '{}',
          PRIMARY KEY(turn_id,step_no)
        );
        CREATE TABLE IF NOT EXISTS project_metadata (
          project_id TEXT PRIMARY KEY REFERENCES projects(id), kind TEXT NOT NULL DEFAULT 'art'
        );
        PRAGMA user_version=4;
        COMMIT;
        """)
        version = 4
    if version == 4:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS asset_metadata (
          asset_id TEXT PRIMARY KEY REFERENCES assets(id), rev INTEGER NOT NULL DEFAULT 0,
          tags TEXT NOT NULL DEFAULT '[]', trashed_at TEXT
        );
        PRAGMA user_version=5;
        COMMIT;
        """)
        version = 5
    if version == 5:
        db.executescript("""
        BEGIN IMMEDIATE;
        ALTER TABLE work_orders ADD COLUMN context_snapshot TEXT NOT NULL DEFAULT '{}';
        PRAGMA user_version=6;
        COMMIT;
        """)
        version = 6
    if version == 6:
        db.executescript("""
        BEGIN IMMEDIATE;
        ALTER TABLE method_publications ADD COLUMN project_id TEXT REFERENCES projects(id);
        ALTER TABLE reference_items ADD COLUMN scope TEXT NOT NULL DEFAULT '{}';
        UPDATE method_publications AS m SET project_id=(
            SELECT w.project_id FROM work_orders w
            WHERE w.id=json_extract(m.detail,'$.work_id')
              AND w.project_id=json_extract(m.detail,'$.project_id')
              AND w.method=m.id
        ) WHERE json_valid(m.detail);
        CREATE INDEX method_project_publications ON method_publications(project_id,id,verified,rev);
        PRAGMA user_version=7;
        COMMIT;
        """)
        version = 7
    if version == 7:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE conversation_settings (
          conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),
          rev INTEGER NOT NULL, choices TEXT NOT NULL
        );
        CREATE TABLE project_model_settings (
          project_id TEXT PRIMARY KEY REFERENCES projects(id),
          rev INTEGER NOT NULL, choices TEXT NOT NULL
        );
        CREATE TABLE connection_checks (
          connection_id TEXT NOT NULL, connection_rev INTEGER NOT NULL, checked_at TEXT NOT NULL, detail TEXT NOT NULL,
          PRIMARY KEY(connection_id,connection_rev),
          FOREIGN KEY(connection_id,connection_rev) REFERENCES connection_versions(connection_id,rev)
        );
        CREATE TABLE art_plans (
          id TEXT NOT NULL, rev INTEGER NOT NULL, project_id TEXT NOT NULL REFERENCES projects(id),
          turn_id TEXT NOT NULL REFERENCES chat_turns(id), message_id TEXT NOT NULL REFERENCES messages(id),
          state TEXT NOT NULL, detail TEXT NOT NULL, proposal_hash TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(id,rev), UNIQUE(turn_id,rev)
        );
        CREATE TABLE art_plan_steps (
          plan_id TEXT NOT NULL, plan_rev INTEGER NOT NULL, step_id TEXT NOT NULL, position INTEGER NOT NULL,
          state TEXT NOT NULL, detail TEXT NOT NULL, work_id TEXT UNIQUE REFERENCES work_orders(id),
          PRIMARY KEY(plan_id,plan_rev,step_id), FOREIGN KEY(plan_id,plan_rev) REFERENCES art_plans(id,rev)
        );
        PRAGMA user_version=8;
        COMMIT;
        """)
        version = 8
    if version == 8:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE method_packages (
          id TEXT NOT NULL, version TEXT NOT NULL, project_scope TEXT NOT NULL DEFAULT '',
          method TEXT NOT NULL, blob TEXT NOT NULL, lifecycle TEXT NOT NULL, evidence TEXT NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(project_scope,id,version)
        );
        CREATE TABLE method_defaults (
          project_scope TEXT NOT NULL DEFAULT '', method TEXT NOT NULL,
          pack_id TEXT NOT NULL, pack_version TEXT NOT NULL, rev INTEGER NOT NULL,
          PRIMARY KEY(project_scope,method)
        );
        CREATE VIRTUAL TABLE knowledge_search USING fts5(
          key UNINDEXED, project_scope UNINDEXED, text, tokenize='trigram'
        );
        INSERT INTO knowledge_search(key,project_scope,text)
          SELECT json_array(project_id,'note:'||id,CAST(rev AS TEXT)),project_id,json_extract(detail,'$.notes')||' '||id
          FROM method_publications WHERE project_id IS NOT NULL AND verified=1 AND json_valid(detail);
        CREATE TABLE prompt_assemblies (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          turn_id TEXT REFERENCES chat_turns(id), work_id TEXT REFERENCES work_orders(id),
          step_no INTEGER, manifest_blob TEXT NOT NULL, payload_blob TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX assembly_turn_step ON prompt_assemblies(turn_id,step_no);
        ALTER TABLE agent_steps ADD COLUMN assembly_id TEXT REFERENCES prompt_assemblies(id);
        CREATE TABLE conversation_summaries (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          turn_id TEXT NOT NULL REFERENCES chat_turns(id), blob TEXT NOT NULL, created_at TEXT NOT NULL
        );
        PRAGMA user_version=9;
        COMMIT;
        """)
        version = 9
    if version == 9:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE work_waits (
          id TEXT PRIMARY KEY, turn_id TEXT NOT NULL REFERENCES chat_turns(id),
          message_id TEXT NOT NULL REFERENCES messages(id), branch_parent_id TEXT,
          plan_id TEXT NOT NULL, plan_rev INTEGER NOT NULL, step_id TEXT NOT NULL,
          work_id TEXT NOT NULL REFERENCES work_orders(id), work_epoch INTEGER NOT NULL,
          state TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(turn_id,work_id,work_epoch)
        );
        CREATE TABLE work_consumptions (
          wait_id TEXT NOT NULL REFERENCES work_waits(id), event_seq INTEGER NOT NULL,
          turn_id TEXT NOT NULL REFERENCES chat_turns(id), work_id TEXT NOT NULL REFERENCES work_orders(id),
          version_id TEXT REFERENCES versions(id), inspection_blob TEXT NOT NULL, created_at TEXT NOT NULL,
          PRIMARY KEY(wait_id,event_seq)
        );
        CREATE TABLE steer_receipts (
          steer_turn_id TEXT PRIMARY KEY REFERENCES chat_turns(id), target_turn_id TEXT NOT NULL REFERENCES chat_turns(id),
          state TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
        );
        INSERT OR IGNORE INTO work_waits
          SELECT 'wait_'||lower(hex(randomblob(16))),p.turn_id,t.message_id,json_extract(t.context,'$.branch_parent_id'),
                 s.plan_id,s.plan_rev,s.step_id,w.id,w.epoch,'pending',w.created_at
          FROM art_plan_steps s JOIN art_plans p ON p.id=s.plan_id AND p.rev=s.plan_rev
          JOIN chat_turns t ON t.id=p.turn_id JOIN work_orders w ON w.id=s.work_id
          WHERE t.mode='auto' AND p.state NOT IN ('completed','stopped','dismissed');
        PRAGMA user_version=10;
        COMMIT;
        """)
        version = 10
    if version == 10:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE refinement_previews (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          base_version_id TEXT NOT NULL REFERENCES versions(id), recipe_hash TEXT NOT NULL,
          recipe TEXT NOT NULL, preview_blob TEXT NOT NULL, report_blob TEXT NOT NULL, created_at TEXT NOT NULL
        );
        PRAGMA user_version=11;
        COMMIT;
        """)
        version = 11
    if version == 11:
        # An automatically inserted lifetime ceiling was never a user budget.
        # Preserve any limit explicitly saved through the budget command.
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE project_limits_next (
          project_id TEXT PRIMARY KEY REFERENCES projects(id),
          max_requests INTEGER DEFAULT NULL CHECK(max_requests IS NULL OR max_requests>=0),
          reserved INTEGER NOT NULL DEFAULT 0, settled INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO project_limits_next SELECT project_id,
          CASE WHEN max_requests=30 AND NOT EXISTS (
            SELECT 1 FROM commands c WHERE c.scope=project_limits.project_id||'.budget'
          ) THEN NULL ELSE max_requests END, reserved,settled FROM project_limits;
        DROP TABLE project_limits;
        ALTER TABLE project_limits_next RENAME TO project_limits;
        PRAGMA user_version=12;
        COMMIT;
        """)
        version = 12
    if version == 12:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS project_art_settings (
          project_id TEXT PRIMARY KEY REFERENCES projects(id), fps INTEGER NOT NULL,
          export_note TEXT NOT NULL, preferred_methods TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_locations (
          project_id TEXT PRIMARY KEY REFERENCES projects(id), game_root TEXT, host TEXT
        );
        CREATE TABLE IF NOT EXISTS project_characters (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          name TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_materials (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
          category TEXT NOT NULL, character_id TEXT REFERENCES project_characters(id),
          asset_id TEXT REFERENCES assets(id), in_game_version_id TEXT REFERENCES versions(id),
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS import_batches (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS asset_classifications (
          asset_id TEXT PRIMARY KEY REFERENCES assets(id), category TEXT NOT NULL,
          character_id TEXT REFERENCES project_characters(id)
        );
        CREATE TABLE IF NOT EXISTS import_batch_items (
          batch_id TEXT NOT NULL REFERENCES import_batches(id), asset_id TEXT NOT NULL REFERENCES assets(id),
          version_id TEXT NOT NULL REFERENCES versions(id), paths TEXT NOT NULL,
          PRIMARY KEY(batch_id,version_id)
        );
        CREATE TABLE IF NOT EXISTS version_annotations (
          id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id),
          note TEXT NOT NULL, location TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS version_annotation_history ON version_annotations(version_id,created_at);
        CREATE TABLE IF NOT EXISTS art_handoffs (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          version_id TEXT NOT NULL REFERENCES versions(id), work_id TEXT UNIQUE REFERENCES work_orders(id),
          detail TEXT NOT NULL, created_at TEXT NOT NULL
        );
        PRAGMA user_version=13;
        COMMIT;
        """)
        version = 13
    if version == 13:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS imported_links (
          project_id TEXT NOT NULL REFERENCES projects(id),
          source_id TEXT NOT NULL, destination_id TEXT NOT NULL,
          PRIMARY KEY(project_id,source_id)
        );
        CREATE INDEX IF NOT EXISTS imported_links_source ON imported_links(source_id);
        PRAGMA user_version=14;
        COMMIT;
        """)
        version = 14
    if version == 14:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS game_delivery_files (
          project_id TEXT NOT NULL REFERENCES projects(id), root TEXT NOT NULL, path TEXT NOT NULL,
          digest TEXT NOT NULL, delivery_id TEXT NOT NULL REFERENCES deliveries(id), created_at TEXT NOT NULL,
          PRIMARY KEY(project_id,root,path)
        );
        CREATE TABLE IF NOT EXISTS game_deployments (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), detail TEXT NOT NULL, created_at TEXT NOT NULL
        );
        PRAGMA user_version=15;
        COMMIT;
        """)
        version = 15
    if version == 15:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS character_setting_reviews (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          setting_version_id TEXT NOT NULL REFERENCES versions(id), affected_version_id TEXT NOT NULL REFERENCES versions(id),
          decision TEXT NOT NULL CHECK(decision IN ('keep','check')), updated_at TEXT NOT NULL,
          UNIQUE(setting_version_id,affected_version_id)
        );
        PRAGMA user_version=16;
        COMMIT;
        """)
        version = 16
    if version == 16:
        columns = {column[1] for column in db.execute("PRAGMA table_info(reference_items)")}
        retire = "ALTER TABLE reference_items ADD COLUMN retired_at TEXT;" if "retired_at" not in columns else ""
        db.executescript("BEGIN IMMEDIATE;\n" + retire + "\nPRAGMA user_version=17;\nCOMMIT;")
