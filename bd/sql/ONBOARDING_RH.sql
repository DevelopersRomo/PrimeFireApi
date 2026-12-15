-- PrimeFire Onboarding RH — single manual schema and optional draft-seed script.
-- Select the target database explicitly. Run the same file once per approved tenant.
-- NULL installs schema/module definitions only. On a later run, set the ID of an
-- authorized operator to insert missing inactive draft rules after assigning scoped grants.
-- No role grants, country activation, employee records, or documents are created.
SET NOCOUNT ON;
SET XACT_ABORT ON;
DECLARE @ActorEmployeeId int = NULL;
BEGIN TRY
BEGIN TRANSACTION;
DECLARE @country_type_0 sysname = (
    SELECT TYPE_NAME(system_type_id)
    FROM sys.columns
    WHERE object_id = OBJECT_ID(N'dbo.countries') AND name = N'country_id'
);

IF @country_type_0 IS NULL OR @country_type_0 NOT IN (N'smallint', N'int')
    THROW 51000, 'Expected dbo.countries.country_id with type smallint or int.', 1;

IF OBJECT_ID(N'dbo.onboarding_role_countries', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_role_countries (
        role_id int NOT NULL,
        country_id ' + @country_type_0 + N' NOT NULL,
        CONSTRAINT pk_onboarding_role_countries PRIMARY KEY (role_id, country_id),
        CONSTRAINT fk_onboarding_country_role FOREIGN KEY (role_id) REFERENCES dbo.roles(role_id) ON DELETE CASCADE,
        CONSTRAINT fk_onboarding_role_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id)
    );');
END;

IF OBJECT_ID(N'dbo.onboarding_employee_contexts', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_employee_contexts (
        employee_id int NOT NULL,
        country_id ' + @country_type_0 + N' NOT NULL,
        location nvarchar(160) NOT NULL,
        project nvarchar(160) NULL,
        trade nvarchar(100) NOT NULL,
        subtype nvarchar(100) NULL,
        updated_by int NOT NULL,
        CONSTRAINT pk_onboarding_employee_contexts PRIMARY KEY (employee_id),
        CONSTRAINT fk_onboarding_context_employee FOREIGN KEY (employee_id) REFERENCES dbo.employees(employee_id),
        CONSTRAINT fk_onboarding_context_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id)
    );');
END;

IF NOT EXISTS (SELECT 1 FROM dbo.modules WHERE module_key = N'onboarding')
    INSERT INTO dbo.modules (module_key, module_name, description, is_active)
    VALUES (N'onboarding', N'Onboarding RH', N'Employee onboarding access and context management', 1);

DECLARE @parent_id int = (SELECT module_id FROM dbo.modules WHERE module_key = N'onboarding');

IF NOT EXISTS (SELECT 1 FROM dbo.modules WHERE module_key = N'onboarding-review')
    INSERT INTO dbo.modules (module_key, module_name, description, is_active, parent_module_id)
    VALUES (N'onboarding-review', N'Onboarding RH Review', N'Review employee evidence within country scope', 1, @parent_id);

IF NOT EXISTS (SELECT 1 FROM dbo.modules WHERE module_key = N'onboarding-catalog')
    INSERT INTO dbo.modules (module_key, module_name, description, is_active, parent_module_id)
    VALUES (N'onboarding-catalog', N'Onboarding RH Catalog', N'Manage onboarding requirements independently of review', 1, @parent_id);

IF OBJECT_ID(N'dbo.onboarding_role_countries', N'U') IS NULL
    THROW 51000, 'Run CREATE_ONBOARDING_MODULE.sql first.', 1;

DECLARE @country_type_1 sysname = (
    SELECT TYPE_NAME(system_type_id) FROM sys.columns
    WHERE object_id = OBJECT_ID(N'dbo.countries') AND name = N'country_id'
);
IF @country_type_1 IS NULL OR @country_type_1 NOT IN (N'smallint', N'int')
    THROW 51000, 'Expected dbo.countries.country_id with type smallint or int.', 1;

IF OBJECT_ID(N'dbo.onboarding_catalog_countries', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_catalog_countries (
        country_id ' + @country_type_1 + N' NOT NULL,
        is_enabled bit NOT NULL CONSTRAINT df_onb_country_enabled DEFAULT (0),
        CONSTRAINT pk_onb_catalog_countries PRIMARY KEY (country_id),
        CONSTRAINT fk_onb_catalog_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id)
    );');
END;

IF OBJECT_ID(N'dbo.onboarding_catalog_trades', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_catalog_trades (
        country_id ' + @country_type_1 + N' NOT NULL,
        trade nvarchar(100) NOT NULL,
        subtype nvarchar(100) NOT NULL,
        is_enabled bit NOT NULL,
        CONSTRAINT pk_onb_catalog_trades PRIMARY KEY (country_id, trade, subtype),
        CONSTRAINT fk_onb_trade_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id)
    );');
END;

IF OBJECT_ID(N'dbo.onboarding_catalog_requirements', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_catalog_requirements (
        requirement_id int IDENTITY(1, 1) NOT NULL,
        country_id ' + @country_type_1 + N' NOT NULL,
        trade nvarchar(100) NULL,
        subtype nvarchar(100) NULL,
        title nvarchar(160) NOT NULL,
        kind nvarchar(16) NOT NULL,
        reason nvarchar(500) NOT NULL,
        owner nvarchar(160) NOT NULL,
        requires_file bit NOT NULL,
        i9_evidence bit NOT NULL CONSTRAINT df_onb_catalog_i9 DEFAULT (0),
        is_active bit NOT NULL CONSTRAINT df_onb_requirement_active DEFAULT (0),
        CONSTRAINT pk_onb_catalog_requirements PRIMARY KEY (requirement_id),
        CONSTRAINT fk_onb_requirement_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id),
        CONSTRAINT ck_onb_requirement_kind CHECK (kind IN (N''base'', N''policy'', N''conditional'', N''data'', N''hr_task'')),
        CONSTRAINT ck_onb_requirement_not_upload CHECK (requires_file = 0 OR kind NOT IN (N''data'', N''hr_task'')),
        CONSTRAINT ck_onb_requirement_subtype CHECK (subtype IS NULL OR trade IS NOT NULL)
    );
    CREATE INDEX ix_onb_requirement_country ON dbo.onboarding_catalog_requirements (country_id, requirement_id);');
END;
IF COL_LENGTH(N'dbo.onboarding_catalog_requirements', N'i9_evidence') IS NULL
    EXEC(N'ALTER TABLE dbo.onboarding_catalog_requirements ADD i9_evidence bit NOT NULL CONSTRAINT df_onb_catalog_i9 DEFAULT (0);');


IF OBJECT_ID(N'dbo.onboarding_catalog_changes', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_catalog_changes (
        change_id bigint IDENTITY(1, 1) NOT NULL,
        country_id ' + @country_type_1 + N' NOT NULL,
        entity_type nvarchar(32) NOT NULL,
        entity_key nvarchar(512) NOT NULL,
        actor_id int NOT NULL,
        before_json nvarchar(max) NULL,
        after_json nvarchar(max) NOT NULL,
        changed_at datetime2 NOT NULL CONSTRAINT df_onb_catalog_changed_at DEFAULT SYSUTCDATETIME(),
        CONSTRAINT pk_onb_catalog_changes PRIMARY KEY (change_id),
        CONSTRAINT fk_onb_catalog_change_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id)
    );
    CREATE INDEX ix_onb_catalog_change_country ON dbo.onboarding_catalog_changes (country_id, change_id);');
END;

IF OBJECT_ID(N'dbo.onboarding_catalog_requirements', N'U') IS NULL
    THROW 51000, 'Run CREATE_ONBOARDING_CATALOG.sql first.', 1;

DECLARE @country_type_2 sysname = (
    SELECT TYPE_NAME(system_type_id) FROM sys.columns
    WHERE object_id = OBJECT_ID(N'dbo.countries') AND name = N'country_id'
);
IF @country_type_2 IS NULL OR @country_type_2 NOT IN (N'smallint', N'int')
    THROW 51000, 'Expected dbo.countries.country_id with type smallint or int.', 1;

IF OBJECT_ID(N'dbo.onboarding_employee_requirements', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_employee_requirements (
        assignment_id int IDENTITY(1,1) NOT NULL,
        employee_id int NOT NULL,
        country_id ' + @country_type_2 + N' NOT NULL,
        requirement_id int NOT NULL,
        trade nvarchar(100) NULL,
        subtype nvarchar(100) NULL,
        title nvarchar(160) NOT NULL,
        kind nvarchar(16) NOT NULL,
        reason nvarchar(500) NOT NULL,
        owner nvarchar(160) NOT NULL,
        requires_file bit NOT NULL,
        i9_evidence bit NOT NULL CONSTRAINT df_onb_assignment_i9 DEFAULT (0),
        is_applicable bit NULL,
        decision_reason nvarchar(500) NULL,
        decided_by int NULL,
        CONSTRAINT pk_onb_assignments PRIMARY KEY (assignment_id),
        CONSTRAINT uq_onb_assignment_scope UNIQUE (employee_id, country_id, requirement_id),
        CONSTRAINT fk_onb_assignment_employee FOREIGN KEY (employee_id) REFERENCES dbo.employees(employee_id),
        CONSTRAINT fk_onb_assignment_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id),
        CONSTRAINT fk_onb_assignment_rule FOREIGN KEY (requirement_id) REFERENCES dbo.onboarding_catalog_requirements(requirement_id),
        CONSTRAINT ck_onb_assignment_no_file CHECK (requires_file = 0 OR kind NOT IN (N''data'', N''hr_task'')),
        CONSTRAINT ck_onb_assignment_applicability CHECK (
            (kind <> N''conditional'' AND is_applicable IS NOT NULL AND is_applicable = 1 AND decision_reason IS NULL AND decided_by IS NULL)
            OR (kind = N''conditional'' AND ((is_applicable IS NULL AND decision_reason IS NULL AND decided_by IS NULL)
                OR (is_applicable IS NOT NULL AND decision_reason IS NOT NULL AND decided_by IS NOT NULL)))
        )
    );');
END;
IF COL_LENGTH(N'dbo.onboarding_employee_requirements', N'i9_evidence') IS NULL
    EXEC(N'ALTER TABLE dbo.onboarding_employee_requirements ADD i9_evidence bit NOT NULL CONSTRAINT df_onb_assignment_i9 DEFAULT (0);');


IF OBJECT_ID(N'dbo.onboarding_requirement_events', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.onboarding_requirement_events (
        event_id bigint IDENTITY(1,1) NOT NULL,
        assignment_id int NOT NULL,
        actor_id int NOT NULL,
        action nvarchar(32) NOT NULL,
        before_json nvarchar(max) NULL,
        after_json nvarchar(max) NOT NULL,
        recorded_at datetime2 NOT NULL CONSTRAINT df_onb_event_time DEFAULT SYSUTCDATETIME(),
        CONSTRAINT pk_onb_requirement_events PRIMARY KEY (event_id),
        CONSTRAINT fk_onb_event_assignment FOREIGN KEY (assignment_id)
            REFERENCES dbo.onboarding_employee_requirements(assignment_id)
    );
    CREATE INDEX ix_onb_events_assignment ON dbo.onboarding_requirement_events (assignment_id, event_id);
END;

-- Preserve restricted access if the previous inactive draft seed was already applied.
EXEC(N'UPDATE r SET i9_evidence = 1
    FROM dbo.onboarding_catalog_requirements r JOIN dbo.countries c ON c.country_id = r.country_id
    WHERE c.name IN (N''US'', N''PR'') AND r.title = N''I-9 supporting documents''
      AND r.kind = N''conditional'' AND r.requires_file = 1 AND r.i9_evidence = 0;
    UPDATE a SET i9_evidence = 1
    FROM dbo.onboarding_employee_requirements a JOIN dbo.onboarding_catalog_requirements r ON r.requirement_id = a.requirement_id
    WHERE r.i9_evidence = 1 AND a.title = N''I-9 supporting documents'' AND a.i9_evidence = 0;');

-- Protected employee files and independent review/clearance.
IF OBJECT_ID(N'dbo.onboarding_cases', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_cases (
        employee_id int NOT NULL,
        country_id ' + @country_type_0 + N' NOT NULL,
        stage nvarchar(16) NOT NULL,
        i9_choice nvarchar(16) NULL,
        i9_method nvarchar(20) NULL,
        i9_form_version nvarchar(40) NULL,
        i9_verified_at datetime2 NULL,
        i9_verified_by int NULL,
        safety_status nvarchar(16) NULL,
        safety_reason nvarchar(500) NULL,
        safety_at datetime2 NULL,
        safety_by int NULL,
        CONSTRAINT pk_onboarding_cases PRIMARY KEY (employee_id, country_id),
        CONSTRAINT fk_onb_case_employee FOREIGN KEY (employee_id) REFERENCES dbo.employees(employee_id),
        CONSTRAINT fk_onb_case_country FOREIGN KEY (country_id) REFERENCES dbo.countries(country_id),
        CONSTRAINT ck_onb_case_stage CHECK (stage IN (N''draft'', N''submitted'')),
        CONSTRAINT ck_onb_i9_choice CHECK (i9_choice IN (N''list_a'', N''list_b_and_c'')),
        CONSTRAINT ck_onb_i9_method CHECK (i9_method IN (N''original_documents'', N''dhs_alternative'')),
        CONSTRAINT ck_onb_safety_status CHECK (safety_status IN (N''pending'', N''cleared'', N''restricted''))
    );
    CREATE INDEX ix_onb_case_queue ON dbo.onboarding_cases (stage, country_id, employee_id);');
END;

IF OBJECT_ID(N'dbo.onboarding_files', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_files (
        document_id int IDENTITY(1,1) NOT NULL,
        employee_id int NOT NULL,
        country_id ' + @country_type_0 + N' NOT NULL,
        assignment_id int NULL,
        slot nvarchar(32) NOT NULL,
        version int NOT NULL,
        is_current bit NOT NULL,
        is_i9 bit NOT NULL,
        legal_hold bit NOT NULL CONSTRAINT df_onb_file_legal_hold DEFAULT (0),
        file_key nvarchar(64) NOT NULL,
        filename nvarchar(160) NOT NULL,
        media_type nvarchar(40) NOT NULL,
        size_bytes int NOT NULL,
        status nvarchar(16) NOT NULL,
        uploaded_by int NOT NULL,
        uploaded_at datetime2 NOT NULL,
        credential_expires_on date NULL,
        retain_until datetime2 NOT NULL,
        review_comment nvarchar(500) NULL,
        reviewer_id int NULL,
        reviewed_at datetime2 NULL,
        purged_at datetime2 NULL,
        CONSTRAINT pk_onboarding_files PRIMARY KEY (document_id),
        CONSTRAINT fk_onb_file_case FOREIGN KEY (employee_id, country_id) REFERENCES dbo.onboarding_cases(employee_id, country_id),
        CONSTRAINT fk_onb_file_assignment FOREIGN KEY (assignment_id) REFERENCES dbo.onboarding_employee_requirements(assignment_id),
        CONSTRAINT uq_onb_file_version UNIQUE (employee_id, country_id, assignment_id, slot, version),
        CONSTRAINT uq_onb_file_storage_key UNIQUE (file_key),
        CONSTRAINT ck_onb_file_status CHECK (status IN (N''received'', N''in_review'', N''approved'', N''correction'')),
        CONSTRAINT ck_onb_file_size CHECK (size_bytes > 0 AND size_bytes <= 10485760),
        CONSTRAINT ck_onb_file_reviewer CHECK (reviewer_id IS NULL OR (reviewer_id <> employee_id AND reviewer_id <> uploaded_by)),
        CONSTRAINT ck_onb_file_category CHECK (assignment_id IS NOT NULL OR slot IN (N''signed_contract'', N''i9_form''))
    );
    CREATE UNIQUE INDEX ux_onb_file_current ON dbo.onboarding_files (employee_id, country_id, assignment_id, slot) WHERE is_current = 1;
    CREATE INDEX ix_onb_file_retention ON dbo.onboarding_files (country_id, retain_until) WHERE purged_at IS NULL;');
END;

IF OBJECT_ID(N'dbo.onboarding_case_events', N'U') IS NULL
BEGIN
    EXEC(N'CREATE TABLE dbo.onboarding_case_events (
        event_id bigint IDENTITY(1,1) NOT NULL,
        employee_id int NOT NULL,
        country_id ' + @country_type_0 + N' NOT NULL,
        actor_id int NOT NULL,
        document_id int NULL,
        action nvarchar(32) NOT NULL,
        details nvarchar(max) NULL,
        occurred_at datetime2 NOT NULL CONSTRAINT df_onb_case_event_time DEFAULT SYSUTCDATETIME(),
        CONSTRAINT pk_onb_case_events PRIMARY KEY (event_id),
        CONSTRAINT fk_onb_case_event_document FOREIGN KEY (document_id) REFERENCES dbo.onboarding_files(document_id)
    );
    CREATE INDEX ix_onb_case_event_employee ON dbo.onboarding_case_events (employee_id, country_id, event_id);');
END;

INSERT INTO dbo.modules (module_key, module_name, description, is_active, parent_module_id)
SELECT item.module_key, item.module_name, item.description, 1, @parent_id
FROM (VALUES
    (N'onboarding-i9', N'Onboarding RH I-9', N'Access restricted I-9 evidence and record verification'),
    (N'onboarding-safety', N'Onboarding RH Safety', N'Confirm site clearance independently of document approval'),
    (N'onboarding-retention', N'Onboarding RH Retention', N'Purge expired private evidence with country scope')
) item (module_key, module_name, description)
WHERE NOT EXISTS (SELECT 1 FROM dbo.modules m WHERE m.module_key = item.module_key);

-- Roles/Permissions hides parent modules (they are menu groups), so `onboarding` must be a leaf
-- to be grantable from the UI. Group all six grants under a permission-less parent.
IF NOT EXISTS (SELECT 1 FROM dbo.modules WHERE module_key = N'onboarding-rh')
    INSERT INTO dbo.modules (module_key, module_name, description, is_active)
    VALUES (N'onboarding-rh', N'Onboarding RH', N'Menu group for Onboarding RH permissions', 1);
DECLARE @group_id int = (SELECT module_id FROM dbo.modules WHERE module_key = N'onboarding-rh');
UPDATE dbo.modules SET parent_module_id = @group_id
WHERE module_key IN (N'onboarding', N'onboarding-review', N'onboarding-catalog', N'onboarding-i9',
                     N'onboarding-safety', N'onboarding-retention')
  AND (parent_module_id IS NULL OR parent_module_id <> @group_id);
UPDATE dbo.modules SET module_name = N'Onboarding RH Employee Files'
WHERE module_key = N'onboarding' AND module_name = N'Onboarding RH';


-- Draft catalog: skipped unless a real employee with all four scoped grants is supplied.
IF @ActorEmployeeId IS NOT NULL
BEGIN
IF @ActorEmployeeId IS NULL
    THROW 51000, 'Set @ActorEmployeeId to the authorized employee running this draft seed.', 1;

DECLARE @country_map table (code nvarchar(2) PRIMARY KEY, country_id int NOT NULL UNIQUE);
INSERT INTO @country_map (code, country_id)
SELECT UPPER(name), country_id FROM dbo.countries WHERE UPPER(name) IN (N'PR', N'DO', N'US', N'MX');
IF (SELECT COUNT(*) FROM @country_map) <> 4
    THROW 51000, 'Verify that this database has one country row for each of PR, DO, US and MX.', 1;

IF EXISTS (
    SELECT 1 FROM @country_map AS c
    WHERE NOT EXISTS (
        SELECT 1 FROM dbo.employee_roles AS er
        JOIN dbo.role_modules AS rm ON rm.role_id = er.role_id
        JOIN dbo.modules AS m ON m.module_id = rm.module_id
        JOIN dbo.onboarding_role_countries AS s ON s.role_id = er.role_id AND s.country_id = c.country_id
        WHERE er.employee_id = @ActorEmployeeId AND m.module_key = N'onboarding-catalog'
          AND m.is_active = 1 AND rm.can_edit = 1
    )
)
    THROW 51000, 'Operator needs the active catalog edit grant and country scope for all seeded countries.', 1;

DECLARE @trades table (code nvarchar(2), trade nvarchar(100), subtype nvarchar(100));
INSERT INTO @trades (code, trade, subtype) VALUES
(N'DO', N'Construction', N''),
(N'DO', N'Electrical', N''),
(N'DO', N'Fire Sprinklers & Fire Alarms', N''),
(N'DO', N'IT', N''),
(N'DO', N'Plumber', N''),
(N'MX', N'Construction', N''),
(N'MX', N'Electrical', N''),
(N'MX', N'Fire Sprinklers & Fire Alarms', N''),
(N'MX', N'IT', N''),
(N'MX', N'Plumber', N''),
(N'PR', N'Construction', N''),
(N'PR', N'Electrical', N''),
(N'PR', N'Fire Sprinklers & Fire Alarms', N''),
(N'PR', N'IT', N''),
(N'PR', N'Plumber', N''),
(N'US', N'Construction', N''),
(N'US', N'Electrical', N''),
(N'US', N'Fire Sprinklers & Fire Alarms', N''),
(N'US', N'IT', N''),
(N'US', N'Plumber', N''),
(N'PR', N'Fire Sprinklers & Fire Alarms', N'Sprinklers'),
(N'PR', N'Fire Sprinklers & Fire Alarms', N'Fire Alarms'),
(N'DO', N'Fire Sprinklers & Fire Alarms', N'Sprinklers'),
(N'DO', N'Fire Sprinklers & Fire Alarms', N'Fire Alarms'),
(N'US', N'Fire Sprinklers & Fire Alarms', N'Sprinklers'),
(N'US', N'Fire Sprinklers & Fire Alarms', N'Fire Alarms'),
(N'MX', N'Fire Sprinklers & Fire Alarms', N'Sprinklers'),
(N'MX', N'Fire Sprinklers & Fire Alarms', N'Fire Alarms');

DECLARE @new_trades table (country_id int, trade nvarchar(100), subtype nvarchar(100), is_enabled bit);
INSERT INTO dbo.onboarding_catalog_trades (country_id, trade, subtype, is_enabled)
OUTPUT inserted.country_id, inserted.trade, inserted.subtype, inserted.is_enabled INTO @new_trades
SELECT c.country_id, seed.trade, seed.subtype, 0 FROM @trades seed JOIN @country_map c ON c.code = seed.code
WHERE NOT EXISTS (
    SELECT 1 FROM dbo.onboarding_catalog_trades t WITH (UPDLOCK, HOLDLOCK)
    WHERE t.country_id = c.country_id AND t.trade = seed.trade AND t.subtype = seed.subtype
);

INSERT INTO dbo.onboarding_catalog_changes (country_id, entity_type, entity_key, actor_id, after_json)
SELECT t.country_id, N'trade', CONCAT(N'["', STRING_ESCAPE(t.trade, 'json'), N'",',
       CASE WHEN t.subtype = N'' THEN N'null]' ELSE CONCAT(N'"', STRING_ESCAPE(t.subtype, 'json'), N'"]') END),
       @ActorEmployeeId,
       (SELECT t.country_id, t.trade, t.subtype, t.is_enabled FOR JSON PATH, WITHOUT_ARRAY_WRAPPER)
FROM @new_trades t;

DECLARE @rules table (code nvarchar(2), trade nvarchar(100), title nvarchar(160), kind nvarchar(16),
                      reason nvarchar(500), owner nvarchar(160), requires_file bit);
INSERT INTO @rules (code, trade, title, kind, reason, owner, requires_file) VALUES
(N'PR', NULL, N'Form I-9', N'base', N'Signed eligibility form; formal verification is separate. Upload: No; official record held by HR', N'Employee signs; HR verifies and retains', 0),
(N'PR', NULL, N'I-9 supporting documents', N'conditional', N'Employee chooses List A or B + C; copy only under applicable rule/policy, never require a specific ID, passport or SSN card. Upload: Yes only when copy applies', N'Employee chooses; HR verifies', 1),
(N'PR', NULL, N'499 R-4 / R-4.1', N'base', N'Signed local withholding certificate. Upload: No; signed form held by Payroll', N'Payroll', 0),
(N'PR', NULL, N'Federal W-4', N'conditional', N'Only if wages are subject to federal withholding. Upload: No; signed form held by Payroll', N'Payroll', 0),
(N'PR', NULL, N'SSN', N'data', N'Payroll data; no SSN-card requirement for I-9. Upload: No', N'Payroll', 0),
(N'PR', NULL, N'CV / work history', N'policy', N'Experience; equivalent work history is acceptable. Upload: Yes for PDF; no for accepted non-file equivalent', N'Employee / HR', 1),
(N'PR', NULL, N'Direct-deposit authorization', N'conditional', N'Only when used; minimize bank evidence. Upload: No; managed by Payroll', N'Payroll', 0),
(N'DO', NULL, N'Cédula / accepted identification', N'policy', N'Identity; accept applicable foreign ID. Upload: Yes', N'Employee / HR', 1),
(N'DO', NULL, N'Work authorization', N'conditional', N'When immigration status requires it; verify scope and validity. Upload: Yes if triggered', N'Employee / HR', 1),
(N'DO', NULL, N'NSS, ARS and AFP', N'data', N'Affiliation data; handle unassigned NSS without requiring a card. Upload: No', N'Payroll', 0),
(N'DO', NULL, N'TSS/SUIR registration', N'hr_task', N'Employer registration and follow-up. Upload: No', N'HR / Payroll', 0),
(N'DO', NULL, N'IR-10', N'conditional', N'Single withholding-agent election when there are multiple employers. Upload: No; form held by Payroll', N'Payroll', 0),
(N'DO', NULL, N'CV / work history', N'policy', N'Equivalent history is acceptable. Upload: Yes for PDF; no for accepted non-file equivalent', N'Employee / HR', 1),
(N'DO', NULL, N'Contract / payment', N'hr_task', N'Signed contract; bank authorization when applicable. Upload: No; held by HR / Payroll', N'HR / Payroll', 0),
(N'US', NULL, N'Form I-9 (English)', N'base', N'Official eligibility verification. Upload: No; official record held by HR', N'Employee signs; HR verifies and retains', 0),
(N'US', NULL, N'I-9 supporting documents', N'conditional', N'Employee chooses List A or B + C; copy only under applicable rule/policy. Upload: Yes only when copy applies', N'Employee chooses; HR verifies', 1),
(N'US', NULL, N'Federal W-4', N'base', N'Federal withholding, not proof of eligibility to work. Upload: No; signed form held by Payroll', N'Payroll', 0),
(N'US', NULL, N'State/local withholding forms', N'conditional', N'Depends on residence and work jurisdiction. Upload: No; forms held by Payroll', N'Payroll', 0),
(N'US', NULL, N'SSN', N'data', N'Payroll data, not a specific I-9 document mandate. Upload: No', N'Payroll', 0),
(N'US', NULL, N'CV / work history', N'policy', N'Equivalent history is acceptable. Upload: Yes for PDF; no for accepted non-file equivalent', N'Employee / HR', 1),
(N'US', NULL, N'Direct-deposit authorization', N'conditional', N'Only when selected. Upload: No; managed by Payroll', N'Payroll', 0),
(N'MX', NULL, N'Official ID', N'policy', N'INE, passport or other HR-accepted ID. Upload: Yes', N'Employee / HR', 1),
(N'MX', NULL, N'CURP / NSS; RFC and fiscal data', N'data', N'Affiliation and payroll data; supporting verification only if needed; no mandatory CSF. Upload: No; exceptions handled by HR / Payroll', N'Payroll', 0),
(N'MX', NULL, N'IMSS registration or re-entry', N'hr_task', N'Employer obligation. Upload: No', N'HR / Payroll', 0),
(N'MX', NULL, N'Immigration/work authorization', N'conditional', N'When required by immigration status. Upload: Yes if triggered', N'Employee / HR', 1),
(N'MX', NULL, N'CV / work history', N'policy', N'Equivalent history is acceptable. Upload: Yes for PDF; no for accepted non-file equivalent', N'Employee / HR', 1),
(N'MX', NULL, N'Contract / payment', N'hr_task', N'Signed contract; deposit authorization when used. Upload: No; held by HR / Payroll', N'HR / Payroll', 0),
(N'MX', NULL, N'Proof of address', N'conditional', N'Only if a justified policy applies. Upload: No in this draft; HR handles the exception', N'HR', 0),
(N'PR', NULL, N'Signed contract where not listed separately above', N'hr_task', N'Capture signed contract under S6; separate from employee upload progress under the current design. Upload: No in employee uploader; signed file held by HR', N'HR', 0),
(N'US', NULL, N'Signed contract where not listed separately above', N'hr_task', N'Capture signed contract under S6; separate from employee upload progress under the current design. Upload: No in employee uploader; signed file held by HR', N'HR', 0),
(N'PR', NULL, N'Driver''s license', N'conditional', N'Only when the role requires driving (S6). Upload: Yes if triggered', N'Employee provides; HR verifies', 1),
(N'DO', NULL, N'Driver''s license', N'conditional', N'Only when the role requires driving (S6). Upload: Yes if triggered', N'Employee provides; HR verifies', 1),
(N'US', NULL, N'Driver''s license', N'conditional', N'Only when the role requires driving (S6). Upload: Yes if triggered', N'Employee provides; HR verifies', 1),
(N'MX', NULL, N'Driver''s license', N'conditional', N'Only when the role requires driving (S6). Upload: Yes if triggered', N'Employee provides; HR verifies', 1),
(N'PR', N'Plumber', N'Credentials and task evidence', N'conditional', N'master/journeyman plumbing license according to function; trade training, hot work, confined spaces or heights according to exposure', N'Employee → Safety', 1),
(N'PR', N'Fire Sprinklers & Fire Alarms', N'Credentials and task evidence', N'conditional', N'electrical/plumbing/engineering credential according to function and AHJ; NICET or manufacturer certification only if required; NFPA 13/25 for sprinklers or NFPA 72 for alarms and task safety as applicable', N'Employee → Safety', 1),
(N'PR', N'Construction', N'Credentials and task evidence', N'conditional', N'operator or regulated-trade credential; induction, PPE, heights, platforms, scaffolds, excavation and hot work according to exposure', N'Employee → Safety', 1),
(N'PR', N'Electrical', N'Credentials and task evidence', N'conditional', N'perito/assistant/apprentice credential according to category and supervision; electrical safety, LOTO and task training', N'Employee → Safety', 1),
(N'PR', N'IT', N'Scope verification', N'hr_task', N'check whether assigned cabling is regulated; no general IT license', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0),
(N'PR', N'IT', N'NDA', N'conditional', N'When applicable; HR retains signed NDA outside employee uploader.', N'HR', 0),
(N'PR', N'IT', N'Credentials and task evidence', N'conditional', N'technical qualification if required, induction only for field work', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 1),
(N'PR', N'IT', N'Policy acknowledgements', N'policy', N'security and acceptable-use acknowledgements', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0),
(N'DO', N'Plumber', N'Scope verification', N'hr_task', N'check local/contract and task requirements; no universal license assumed', N'Safety (check); employee → Safety (evidence)', 0),
(N'DO', N'Plumber', N'Credentials and task evidence', N'conditional', N'applicable credential, trade training (e.g. INFOTEP if available), welding, confined spaces or heights', N'Safety (check); employee → Safety (evidence)', 1),
(N'DO', N'Fire Sprinklers & Fire Alarms', N'Credentials and task evidence', N'conditional', N'SIE for regulated electrical work; credentials required by authority/client and licensed professional as applicable; NFPA 13/25 or 72, manufacturer/NICET if contract requires it, task safety', N'Employee → Safety', 1),
(N'DO', N'Construction', N'Credentials and task evidence', N'conditional', N'equipment or regulated-trade credential; induction, PPE, heights, scaffolds, platforms, excavation or hot work according to task', N'Employee → Safety', 1),
(N'DO', N'Electrical', N'Credentials and task evidence', N'conditional', N'applicable SIE license/card by level and category; validate expiry, competency and electrical safety training by function', N'Employee → Safety', 1),
(N'DO', N'IT', N'NDA', N'conditional', N'When applicable; HR retains signed NDA outside employee uploader.', N'HR', 0),
(N'DO', N'IT', N'Credentials and task evidence', N'conditional', N'SIE only for regulated electrical work; job-relevant training/certifications, safety only for relevant field work', N'Employee → HR / Safety; HR (NDA)', 1),
(N'DO', N'IT', N'Policy acknowledgements', N'policy', N'cybersecurity and acceptable-use acknowledgements', N'Employee → HR / Safety; HR (NDA)', 0),
(N'US', N'Plumber', N'Credentials and task evidence', N'conditional', N'state/local license or registration by level (TX example: TSBPE); trade training, backflow, welding, confined spaces or heights by task', N'Employee → Safety', 1),
(N'US', N'Fire Sprinklers & Fire Alarms', N'Credentials and task evidence', N'conditional', N'jurisdiction/function credential (TX examples: TDI alarm technician/APS or sprinkler RME); NICET, ESA or manufacturer only when specifically required; NFPA 13/25 or 72 and safety training by task', N'Employee → Safety', 1),
(N'US', N'Construction', N'Credentials and task evidence', N'conditional', N'operator or specialty credential by task; OSHA 10/30 only if local rule/client requires it; induction, falls, scaffolding, platforms and other training by risk', N'Employee → Safety', 1),
(N'US', N'Electrical', N'Credentials and task evidence', N'conditional', N'state/local category (TX example: TDLR); electrical safety, LOTO, arc flash and equipment training according to task', N'Employee → Safety', 1),
(N'US', N'IT', N'Scope verification', N'hr_task', N'check assigned low-voltage/cabling rules; no general IT license', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0),
(N'US', N'IT', N'NDA', N'conditional', N'When applicable; HR retains signed NDA outside employee uploader.', N'HR', 0),
(N'US', N'IT', N'Credentials and task evidence', N'conditional', N'applicable credential, job certifications, field induction', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 1),
(N'US', N'IT', N'Policy acknowledgements', N'policy', N'cybersecurity and acceptable-use acknowledgements', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0),
(N'MX', N'Plumber', N'Scope verification', N'hr_task', N'check municipal/professional/project requirements; no national general license assumed', N'Safety (check); employee → Safety (evidence)', 0),
(N'MX', N'Plumber', N'Credentials and task evidence', N'conditional', N'applicable credential, plumbing training and DC-3 or other evidence for hot work, heights or confined spaces', N'Safety (check); employee → Safety (evidence)', 1),
(N'MX', N'Fire Sprinklers & Fire Alarms', N'Credentials and task evidence', N'conditional', N'local authority/client and professional credentials as applicable; NFPA 13/25 or 72, manufacturer if required and task safety under applicable NOMs; no blanket NICET requirement', N'Employee → Safety', 1),
(N'MX', N'Construction', N'Credentials and task evidence', N'conditional', N'operator/professional credential by task; induction, PPE, NOM-031 and DC-3/other evidence for applicable heights (NOM-009), welding (NOM-027) or confined spaces (NOM-033)', N'Employee → Safety', 1),
(N'MX', N'Electrical', N'Credentials and task evidence', N'conditional', N'title/cédula if the professional function requires it, plus local requirements; electrical safety, NOM-029 for installation maintenance, LOTO and height as applicable', N'Employee → Safety', 1),
(N'MX', N'IT', N'Scope verification', N'hr_task', N'check whether assigned electrical work is regulated; no general IT license', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0),
(N'MX', N'IT', N'NDA', N'conditional', N'When applicable; HR retains signed NDA outside employee uploader.', N'HR', 0),
(N'MX', N'IT', N'Credentials and task evidence', N'conditional', N'applicable credential, title/certification if required, DC-3/induction by risk', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 1),
(N'MX', N'IT', N'Policy acknowledgements', N'policy', N'cybersecurity and acceptable-use acknowledgements', N'HR / Safety (scope and field); employee (evidence/acknowledgements); HR (NDA)', 0);

DECLARE @new_rules table (requirement_id int, country_id int, trade nvarchar(100), subtype nvarchar(100),
    title nvarchar(160), kind nvarchar(16), reason nvarchar(500), owner nvarchar(160), requires_file bit, is_active bit);
INSERT INTO dbo.onboarding_catalog_requirements (country_id, trade, title, kind, reason, owner, requires_file, is_active)
OUTPUT inserted.requirement_id, inserted.country_id, inserted.trade, inserted.subtype, inserted.title,
       inserted.kind, inserted.reason, inserted.owner, inserted.requires_file, inserted.is_active INTO @new_rules
SELECT c.country_id, seed.trade, seed.title, seed.kind, seed.reason, seed.owner, seed.requires_file, 0
FROM @rules seed JOIN @country_map c ON c.code = seed.code
WHERE NOT EXISTS (
    SELECT 1 FROM dbo.onboarding_catalog_requirements r WITH (UPDLOCK, HOLDLOCK)
    WHERE r.country_id = c.country_id AND (r.trade = seed.trade OR (r.trade IS NULL AND seed.trade IS NULL))
      AND r.subtype IS NULL AND r.title = seed.title
);
DECLARE @i9_ids nvarchar(max) = (SELECT requirement_id FROM @new_rules WHERE title = N'I-9 supporting documents' FOR JSON PATH);
EXEC sp_executesql N'UPDATE dbo.onboarding_catalog_requirements SET i9_evidence = 1
    WHERE requirement_id IN (SELECT requirement_id FROM OPENJSON(@ids) WITH (requirement_id int));',
    N'@ids nvarchar(max)', @ids = @i9_ids;

INSERT INTO dbo.onboarding_catalog_changes (country_id, entity_type, entity_key, actor_id, after_json)
SELECT r.country_id, N'requirement', CONVERT(nvarchar(32), r.requirement_id), @ActorEmployeeId,
       (SELECT r.requirement_id, r.country_id, r.trade, r.subtype, r.title, r.kind, r.reason, r.owner,
               r.requires_file, CONVERT(bit, CASE WHEN r.title = N'I-9 supporting documents' THEN 1 ELSE 0 END) AS i9_evidence,
               r.is_active FOR JSON PATH, INCLUDE_NULL_VALUES, WITHOUT_ARRAY_WRAPPER)
FROM @new_rules r;
END;

COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
