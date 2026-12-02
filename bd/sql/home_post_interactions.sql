-- New dashboard interactions. Run in the database that already has dbo.home_posts and dbo.employees.
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID('dbo.home_post_reactions', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.home_post_reactions (
        post_id INT NOT NULL,
        employee_id INT NOT NULL,
        reaction VARCHAR(10) NOT NULL,
        CONSTRAINT pk_home_post_reactions PRIMARY KEY (post_id, employee_id),
        CONSTRAINT fk_home_post_reactions_post FOREIGN KEY (post_id) REFERENCES dbo.home_posts (post_id) ON DELETE CASCADE,
        CONSTRAINT fk_home_post_reactions_employee FOREIGN KEY (employee_id) REFERENCES dbo.employees (employee_id) ON DELETE CASCADE,
        CONSTRAINT ck_home_post_reactions_type CHECK (reaction IN ('like', 'clap', 'love', 'angry'))
    );
END
ELSE IF EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE parent_object_id = OBJECT_ID('dbo.home_post_reactions', 'U')
      AND name = 'ck_home_post_reactions_type'
      AND definition NOT LIKE '%''angry''%'
)
BEGIN
    ALTER TABLE dbo.home_post_reactions DROP CONSTRAINT ck_home_post_reactions_type;
    ALTER TABLE dbo.home_post_reactions WITH CHECK ADD CONSTRAINT ck_home_post_reactions_type
        CHECK (reaction IN ('like', 'clap', 'love', 'angry'));
END

IF OBJECT_ID('dbo.home_post_mentions', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.home_post_mentions (
        post_id INT NOT NULL,
        employee_id INT NOT NULL,
        mentioned_by INT NULL,
        app_url VARCHAR(500) NOT NULL,
        is_current BIT NOT NULL CONSTRAINT df_home_post_mentions_is_current DEFAULT (1),
        last_attempt_at DATETIME NULL,
        sent_at DATETIME NULL,
        CONSTRAINT pk_home_post_mentions PRIMARY KEY (post_id, employee_id),
        CONSTRAINT fk_home_post_mentions_post FOREIGN KEY (post_id) REFERENCES dbo.home_posts (post_id) ON DELETE CASCADE,
        CONSTRAINT fk_home_post_mentions_employee FOREIGN KEY (employee_id) REFERENCES dbo.employees (employee_id) ON DELETE CASCADE
    );
END

IF COL_LENGTH('dbo.home_posts', 'notify_mentions_by_email') IS NULL
BEGIN
    ALTER TABLE dbo.home_posts ADD notify_mentions_by_email BIT NOT NULL
        CONSTRAINT df_home_posts_notify_mentions_by_email DEFAULT (1);
END

COMMIT TRANSACTION;
