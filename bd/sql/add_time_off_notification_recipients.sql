-- Migration: Add time_off_notification_recipients table
-- Extra people copied (CC) on Time Off emails, besides the manager and the requester.
-- country_id is the country of the employee the request belongs to; NULL = every country.
-- on_submitted / on_approved / on_rejected pick which emails the recipient is copied on.
-- Admins (timeoff.admin_actions) manage it from Configuration > Time Off Notifications.
--
-- Run against ALL databases that have a dbo.time_off_requests table:
--   1. Main database (DB_DATABASE)
--   2. Each tenant database
-- The API also creates the table at startup via SQLModel.metadata.create_all.
IF NOT EXISTS (
    SELECT 1
    FROM sys.tables
    WHERE name = 'time_off_notification_recipients'
    AND schema_id = SCHEMA_ID('dbo')
)
BEGIN
    CREATE TABLE [dbo].[time_off_notification_recipients] (
        [recipient_id] INT IDENTITY(1,1) NOT NULL CONSTRAINT [pk_time_off_notification_recipients] PRIMARY KEY,
        [country_id] INT NULL CONSTRAINT [fk_time_off_notification_recipients_country]
            FOREIGN KEY REFERENCES [dbo].[countries] ([country_id]),
        [email] VARCHAR(255) NOT NULL,
        [on_submitted] BIT NOT NULL CONSTRAINT [df_time_off_notification_recipients_on_submitted] DEFAULT (1),
        [on_approved] BIT NOT NULL CONSTRAINT [df_time_off_notification_recipients_on_approved] DEFAULT (1),
        [on_rejected] BIT NOT NULL CONSTRAINT [df_time_off_notification_recipients_on_rejected] DEFAULT (1),
        CONSTRAINT [uq_time_off_notification_recipients_country_email] UNIQUE ([country_id], [email])
    );
END;

-- Example: copy pepito on every Time Off email of Dominican Republic employees,
-- and fulanito only on approvals of Mexico employees.
-- INSERT INTO dbo.time_off_notification_recipients (country_id, email)
-- SELECT country_id, 'pepito@primefire.us' FROM dbo.countries WHERE name = 'Dominican Republic';
-- INSERT INTO dbo.time_off_notification_recipients (country_id, email, on_submitted, on_approved, on_rejected)
-- SELECT country_id, 'fulanito@primefire.us', 0, 1, 0 FROM dbo.countries WHERE name = 'Mexico';
