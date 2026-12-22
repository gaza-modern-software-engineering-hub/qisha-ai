-- AC-036 trainee in-app appeal outcome notification (disposable only).
-- The notification is part of the appeal decision record: it becomes
-- available only for an accepted/rejected appeal, names the handler by
-- role only, and carries a reason only for a rejection. No external
-- delivery channel is introduced by this migration.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE passport.correction_appeal
    ADD COLUMN IF NOT EXISTS notification_channel text,
    ADD COLUMN IF NOT EXISTS notification_state text,
    ADD COLUMN IF NOT EXISTS notification_outcome text,
    ADD COLUMN IF NOT EXISTS notification_handler_role text,
    ADD COLUMN IF NOT EXISTS notification_reason text;
UPDATE passport.correction_appeal
SET notification_channel = 'in_app',
    notification_state = 'available',
    notification_outcome = state,
    notification_handler_role = handler_role,
    notification_reason = CASE WHEN state = 'rejected'
        THEN decision_reason ELSE NULL END
WHERE state IN ('accepted', 'rejected');
ALTER TABLE passport.correction_appeal
    DROP CONSTRAINT IF EXISTS correction_appeal_notification_check;
ALTER TABLE passport.correction_appeal
    ADD CONSTRAINT correction_appeal_notification_check CHECK (
        (state IN ('submitted', 'escalated')
            AND notification_channel IS NULL
            AND notification_state IS NULL
            AND notification_outcome IS NULL
            AND notification_handler_role IS NULL
            AND notification_reason IS NULL)
        OR
        (state IN ('accepted', 'rejected')
            AND notification_channel = 'in_app'
            AND notification_state = 'available'
            AND notification_outcome = state
            AND notification_handler_role = handler_role
            AND notification_handler_role IN ('MEOfficer', 'ExpertApprover')
            AND ((state = 'rejected'
                    AND notification_reason IS NOT NULL
                    AND notification_reason = decision_reason
                    AND length(notification_reason) BETWEEN 1 AND 500)
                OR (state = 'accepted'
                    AND notification_reason IS NULL)))
    );
RESET ROLE;
