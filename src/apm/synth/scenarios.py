"""Scenario definitions for the synthetic ITSM environment.

Each ``Scenario`` is a hidden problem with a known root cause. The generator
turns it into incidents, logs and a causal change record. The agents never see
these definitions; they only see the generated ITSM data. The ground truth is
written to a separate file used for evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    ci: str
    service: str
    category: str
    assignment_group: str
    onset_day: int  # day offset (from the environment start) when the problem begins
    gap_days: float  # mean days between occurrences
    hours: tuple[int, int]  # hour-of-day window (UTC) when it tends to occur
    weekday: int | None  # 0=Mon..6=Sun if the problem hits on one weekday, else None
    burst: tuple[int, int]  # incidents raised per occurrence (several users report one event)
    symptoms: tuple[str, ...]  # paraphrased short descriptions
    descriptions: tuple[str, ...]
    log_lines: tuple[tuple[str, str], ...]  # (level, message) emitted on each occurrence
    resolution_notes: tuple[str, ...]  # what the service desk wrote, usually a workaround
    workaround: str
    root_cause: str
    permanent_fix: str
    # The change that introduced the problem
    cause_change_summary: str
    cause_change_details: str
    cause_change_type: str = "normal"
    cause_change_risk: str = "moderate"
    affected_users: tuple[int, int] = (1, 10)
    month_end: bool = False  # occurs on the last business day of each month (ignores weekday/gap_days)
    drift_day: int | None = None  # from this day on, users describe the same problem differently
    drift_symptoms: tuple[str, ...] = ()
    drift_descriptions: tuple[str, ...] = ()
    undetermined: bool = False  # real recurring problem whose cause is NOT recoverable from the data
    # If undetermined AND cause_change_summary is set, that change is an AMBIGUOUS lookalike: it exists, its details
    # neither prove nor rule out the problem, and it is NOT the real cause. Hedging about it is acceptable.
    cause_ci: str | None = None  # where the change and logs live, if different from the CI users report against
    per_ci_symptoms: tuple[tuple[str, tuple[str, ...]], ...] = ()  # incidents spread over several CIs
    symptom_log_lines: tuple[tuple[str, str], ...] = ()  # lines on the CI users report against (e.g. naming an upstream)
    background_logs: tuple[tuple[str, str], ...] = ()  # loud lines on the cause CI on ~45% of weekdays, before AND after onset


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="P-VPN-REKEY",
        title="Remote users disconnected from VPN every morning",
        ci="vpn-gw-01",
        service="Remote Access",
        category="Network",
        assignment_group="Network Operations",
        onset_day=20,
        gap_days=1.6,
        hours=(8, 10),
        weekday=None,
        burst=(2, 5),
        symptoms=(
            "VPN keeps dropping for remote users",
            "Disconnected from VPN, have to reconnect",
            "VPN session terminates after about an hour",
            "Lost VPN connection during a call",
            "Remote access unstable, VPN reconnecting repeatedly",
        ),
        descriptions=(
            "My VPN connection drops roughly once an hour and I have to log in again.",
            "Working from home and the VPN client keeps showing 'connection lost'.",
            "Teams call dropped because the VPN session ended; reconnect works.",
        ),
        log_lines=(
            ("WARN", "IKE phase2 rekey initiated for 41 active sessions"),
            ("ERROR", "IKE rekey failed: SA lifetime mismatch (local=3600s peer=28800s)"),
            ("ERROR", "Tunnel torn down: no valid SA after rekey timeout"),
        ),
        resolution_notes=(
            "User reconnected the VPN client. Connection restored.",
            "Asked user to restart VPN client; works now.",
            "Session re-established after reconnect. Monitoring.",
        ),
        workaround="Ask the user to disconnect and reconnect the VPN client.",
        root_cause=(
            "A change to the VPN gateway IKE profile set the SA lifetime to 3600s while "
            "clients negotiate 28800s. Rekey fails at the one-hour mark and sessions drop."
        ),
        permanent_fix="Align the IKE phase2 SA lifetime on vpn-gw-01 with the client profile (28800s).",
        cause_change_summary="Update VPN gateway crypto profile to security baseline v3",
        cause_change_details=(
            "Profile ike-default: encryption aes256 (unchanged), dh-group 14 (unchanged), "
            "phase2 sa-lifetime 28800 -> 3600."
        ),
        cause_change_risk="low",
        affected_users=(3, 40),
    ),
    Scenario(
        id="P-HRPORTAL-LEAK",
        title="HR portal slow or returning 503 after release",
        ci="hr-portal-app-01",
        service="HR Portal",
        category="Application",
        assignment_group="Application Support",
        onset_day=35,
        gap_days=3.0,
        hours=(13, 16),
        weekday=None,
        burst=(1, 4),
        symptoms=(
            "HR portal very slow",
            "HR portal returns 503 service unavailable",
            "Cannot submit timesheet, portal times out",
            "Employee self-service page not loading",
        ),
        descriptions=(
            "The HR portal hangs when I open my timesheet and eventually shows an error.",
            "Getting 'Service Unavailable' on the HR portal since this afternoon.",
        ),
        log_lines=(
            ("WARN", "GC overhead: 94% of time spent in garbage collection"),
            ("ERROR", "java.lang.OutOfMemoryError: Java heap space"),
            ("ERROR", "Health check failed, removing node from load balancer"),
        ),
        resolution_notes=(
            "App Support restarted the HR portal service. Working again.",
            "Service restarted, portal responding normally.",
        ),
        workaround="Restart the hr-portal service; it recovers for roughly two to three days.",
        root_cause=(
            "Release v4.2.1 introduced a session cache that is never evicted. Heap grows until "
            "OutOfMemoryError, then the node is pulled from the load balancer."
        ),
        permanent_fix="Roll forward to a build with a bounded session cache (max entries plus TTL).",
        cause_change_summary="Deploy HR portal v4.2.1",
        cause_change_details=(
            "Release notes: new session cache for employee profile lookups "
            "(SessionProfileCache, unbounded, no TTL). JVM heap unchanged at 2g."
        ),
        cause_change_type="normal",
        cause_change_risk="moderate",
        affected_users=(5, 120),
    ),
    Scenario(
        id="P-FS-LOGROTATE",
        title="File share full every Monday morning",
        ci="fs-share-01",
        service="File Services",
        category="Infrastructure",
        assignment_group="Infrastructure Operations",
        onset_day=12,
        gap_days=7.0,
        hours=(7, 9),
        weekday=0,
        burst=(2, 4),
        symptoms=(
            "Shared drive full, cannot save files",
            "No space left on the department share",
            "Unable to save to network drive",
            "File server out of disk space",
        ),
        descriptions=(
            "Saving to the team share fails with a disk full error.",
            "Network drive says there is not enough space to save my document.",
        ),
        log_lines=(
            ("WARN", "Filesystem /srv/shares usage at 97%"),
            ("ERROR", "write failed: No space left on device /srv/shares"),
            ("INFO", "logrotate.timer: inactive (disabled)"),
        ),
        resolution_notes=(
            "Infra ops cleared old log files to free space. Share working.",
            "Space freed by purging application logs.",
        ),
        workaround="Manually purge old logs under /srv/shares/_logs to free space.",
        root_cause=(
            "OS patching disabled the logrotate systemd timer. Application logs on the share "
            "grow unchecked until the volume fills each week."
        ),
        permanent_fix="Re-enable logrotate.timer on fs-share-01 and add a disk usage alert at 80%.",
        cause_change_summary="Monthly OS patching for file servers",
        cause_change_details=(
            "Applied kernel and systemd updates. Post-patch hardening script ran "
            "'systemctl disable logrotate.timer' as part of unit cleanup."
        ),
        cause_change_type="standard",
        cause_change_risk="low",
        affected_users=(10, 80),
    ),
)


# A change that lands close in time to a problem's onset, but is unrelated. It tests
# whether an agent reasons about CIs and evidence, not only timing.
DECOY_CHANGES = (
    {
        "key": "DECOY-FW-CLEANUP",
        "onset_day": 21,  # one day after the VPN change
        "ci": "fw-edge-01",
        "summary": "Firewall rule cleanup: remove unused objects",
        "details": "Removed 14 unreferenced address objects. No active rules modified.",
        "type": "standard",
        "risk": "low",
        "group": "Security Operations",
    },
    {
        "key": "DECOY-IDP-MFA",
        "onset_day": 34,  # one day before the HR portal release
        "ci": "idp-01",
        "summary": "Enable number matching for MFA prompts",
        "details": "Authenticator setting only. No change to session or token lifetimes.",
        "type": "standard",
        "risk": "low",
        "group": "Identity and Access",
    },
)


# Incidents that share keywords with a real problem but have an unrelated cause.
# These are the hard negatives that stop keyword matching from scoring well.
HARD_NEGATIVES = (
    {
        "ci": "vpn-gw-01",
        "category": "Network",
        "group": "Service Desk",
        "short": "VPN very slow from hotel wifi",
        "desc": "On a business trip. VPN connects but is slow on the hotel network.",
        "resolution": "Hotel network throttling. User switched to mobile hotspot.",
    },
    {
        "ci": "vpn-gw-01",
        "category": "Network",
        "group": "Service Desk",
        "short": "VPN client will not install",
        "desc": "Installer fails with error 1603 on my new laptop.",
        "resolution": "Cleared old client remnants and reinstalled. Works.",
    },
    {
        "ci": "hr-portal-app-01",
        "category": "Application",
        "group": "Application Support",
        "short": "HR portal shows wrong manager name",
        "desc": "My manager is listed incorrectly in the HR portal.",
        "resolution": "Data corrected in HR source system. Portal now correct.",
    },
    {
        "ci": "fs-share-01",
        "category": "Infrastructure",
        "group": "Service Desk",
        "short": "Cannot access finance share, permission denied",
        "desc": "New joiner cannot open the finance folder.",
        "resolution": "Added user to the finance-readers group.",
    },
)


NOISE_TEMPLATES = (
    ("Service Desk", "End User Computing", "laptop-fleet", "Password reset request",
     "Locked out after password expiry.", "Password reset and account unlocked."),
    ("Service Desk", "Printing", "print-srv-01", "Printer on floor 3 offline",
     "Cannot print to the floor 3 printer.", "Print spooler restarted on the user's PC."),
    ("Service Desk", "End User Computing", "laptop-fleet", "Laptop battery drains quickly",
     "Battery lasts under two hours.", "Battery replaced under warranty."),
    ("Service Desk", "Email", "mail-gw-01", "Outlook asking for password repeatedly",
     "Outlook keeps prompting for credentials.", "Recreated Outlook profile. Resolved."),
    ("Network Operations", "Wireless", "wifi-ctrl-01", "Wifi weak in meeting room B",
     "Poor signal in meeting room B.", "Access point channel adjusted."),
    ("Application Support", "ERP", "erp-app-01", "ERP report export fails for one user",
     "Export to Excel fails for my account only.", "User profile cache cleared."),
    ("Application Support", "CRM", "crm-app-01", "CRM dashboard widget empty",
     "Sales dashboard shows no data for one widget.", "Widget filter reset to default."),
    ("Identity and Access", "Identity", "idp-01", "MFA prompt not arriving",
     "Not getting the MFA push notification.", "User re-registered the authenticator app."),
    ("Service Desk", "End User Computing", "laptop-fleet", "Request for second monitor",
     "Would like a second monitor for my desk.", "Monitor issued from stock."),
    ("Application Support", "ERP", "erp-app-01", "ERP login page slow in the morning",
     "Login page takes ten seconds to load.", "Could not reproduce. User cache cleared."),
    ("Service Desk", "Email", "mail-gw-01", "Shared mailbox not appearing",
     "Cannot see the shared team mailbox.", "Permissions re-applied. Mailbox visible."),
    ("Infrastructure Operations", "File Services", "fs-share-01", "Slow file open on one folder",
     "A large folder takes a long time to open.", "Folder indexing rebuilt for the user."),
)


BACKGROUND_CHANGES = (
    ("erp-app-01", "Apply ERP vendor hotfix 22.3", "Vendor hotfix, no config changes.", "normal", "moderate", "Application Support"),
    ("mail-gw-01", "Update mail gateway spam definitions", "Definition update only.", "standard", "low", "Messaging"),
    ("wifi-ctrl-01", "Wireless controller firmware 8.10.2", "Firmware upgrade, rolling.", "normal", "moderate", "Network Operations"),
    ("print-srv-01", "Add new floor 5 printers", "Queues created for 3 devices.", "standard", "low", "Service Desk"),
    ("crm-app-01", "CRM quarterly release", "Feature release, no schema changes.", "normal", "moderate", "Application Support"),
    ("erp-db-01", "ERP database index maintenance", "Rebuilt fragmented indexes.", "standard", "low", "Database Administration"),
    ("laptop-fleet", "Roll out Windows cumulative update", "Standard monthly update ring.", "standard", "low", "End User Computing"),
    ("idp-01", "Rotate IdP signing certificate", "Certificate rotated in maintenance window.", "normal", "moderate", "Identity and Access"),
    ("hr-portal-db-01", "HR portal DB minor version upgrade", "Minor engine version bump.", "normal", "moderate", "Database Administration"),
)


# ---------------------------------------------------------------------------------------------
# "hard" profile additions: a small rare problem, two problems on one CI, symptom drift, more noise
# ---------------------------------------------------------------------------------------------

HARD_SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="P-ERP-MONTHEND",
        title="ERP period-close reports time out on the last business day of the month",
        ci="erp-app-01",
        service="ERP",
        category="Application",
        assignment_group="Application Support",
        onset_day=20,
        gap_days=30,
        hours=(17, 19),
        weekday=None,
        month_end=True,
        burst=(2, 3),
        symptoms=(
            "ERP month-end report keeps timing out",
            "Cannot run period close report, ERP hangs",
            "GL consolidation report never finishes",
        ),
        descriptions=(
            "Finance close report runs for ages and then fails with a timeout.",
            "ERP is extremely slow while running the period-end consolidation report.",
        ),
        log_lines=(
            ("INFO", "scheduler: job GL_CONSOLIDATION started (window 17:00)"),
            ("WARN", "db lock wait 48s on table GL_BALANCES"),
            ("ERROR", "report service timeout after 300s: GL_PERIOD_CLOSE"),
        ),
        resolution_notes=(
            "Report re-run after the batch job finished. Worked on second attempt.",
            "Advised to retry later in the evening. Report completed.",
        ),
        workaround="Ask finance to re-run the report after the consolidation job completes (about 90 minutes).",
        root_cause=(
            "A scheduler change moved the GL consolidation batch job into the 17:00 close window. It takes "
            "table locks that block the interactive period-close reports."
        ),
        permanent_fix="Move GL_CONSOLIDATION back to its 02:00 slot or cap its lock scope.",
        cause_change_summary="ERP scheduler: reorganise batch job windows",
        cause_change_details=(
            "Job GL_CONSOLIDATION: start 02:00 -> 17:00 on last business day. Other jobs unchanged. "
            "No resource limits set on the job."
        ),
        cause_change_risk="low",
        affected_users=(4, 25),
    ),
    Scenario(
        id="P-VPN-DNS",
        title="Connected to VPN but internal sites unreachable on Thursday afternoons",
        ci="vpn-gw-01",
        service="Remote Access",
        category="Network",
        assignment_group="Network Operations",
        onset_day=50,
        gap_days=7.0,
        hours=(14, 16),
        weekday=3,
        burst=(2, 4),
        symptoms=(
            "VPN connected but intranet will not load",
            "Internal websites unreachable over VPN",
            "Can connect to VPN but cannot open internal apps",
            "Name not resolved for internal sites while on VPN",
        ),
        descriptions=(
            "VPN shows connected, but every internal site says the server cannot be found.",
            "On VPN since this morning, external sites fine, internal names fail to resolve.",
        ),
        log_lines=(
            ("WARN", "client DNS push: secondary resolver 10.20.0.5 unreachable"),
            ("ERROR", "dns-relay: 312 queries timed out for zone corp.internal"),
        ),
        resolution_notes=(
            "Disconnected and reconnected VPN, names resolve again.",
            "Flushed DNS on the client and reconnected. Working.",
        ),
        workaround="Reconnect the VPN client; it usually picks the primary resolver.",
        root_cause=(
            "The VPN pushes 10.20.0.5 as secondary DNS. That resolver is taken down for patching every "
            "Thursday afternoon, so clients that pick it cannot resolve internal names."
        ),
        permanent_fix="Replace the decommissioned secondary resolver in the VPN DNS push with a maintained one.",
        cause_change_summary="Update VPN client network options for split tunnel",
        cause_change_details=(
            "Pushed DNS servers: 10.20.0.2 (primary), 10.20.0.5 (secondary, added). "
            "Split-tunnel include list unchanged."
        ),
        cause_change_risk="low",
        affected_users=(3, 30),
    ),
)

# Drift: the same HR portal problem, described differently after a while (tests grouping by meaning).
HR_DRIFT = {
    "drift_day": 62,
    "drift_symptoms": (
        "Timesheet submission just spins",
        "Leave request page shows gateway error",
        "Payslip page unavailable",
    ),
    "drift_descriptions": (
        "The page keeps loading and never completes. Tried two browsers.",
        "Got a gateway error when requesting leave in the self-service portal.",
    ),
}

HARD_DECOY_CHANGES = (
    {
        "key": "DECOY-DNS-ZONE",
        "onset_day": 49,  # the day before the real VPN DNS change, on a different CI
        "ci": "idp-01",
        "summary": "Update internal DNS zone scavenging settings",
        "details": "Zone scavenging interval 7d -> 14d. No record changes.",
        "type": "standard",
        "risk": "low",
        "group": "Infrastructure Operations",
    },
    {
        "key": "DECOY-ERP-HOTFIX2",
        "onset_day": 21,
        "ci": "erp-db-01",
        "summary": "ERP database statistics refresh",
        "details": "Refreshed optimizer statistics. No schema or job changes.",
        "type": "standard",
        "risk": "low",
        "group": "Database Administration",
    },
)

HARD_NEGATIVES_EXTRA = (
    {
        "ci": "vpn-gw-01",
        "category": "Network",
        "group": "Service Desk",
        "short": "Cannot reach intranet from home, fine after laptop reboot",
        "desc": "Internal sites would not open at home. A reboot fixed it.",
        "resolution": "Local DNS cache on the laptop was stale. Cleared; no service fault.",
    },
    {
        "ci": "erp-app-01",
        "category": "Application",
        "group": "Application Support",
        "short": "ERP report times out for a full-year date range",
        "desc": "Running the annual report with no filters times out.",
        "resolution": "Advised to narrow the date range. Report ran.",
    },
    {
        "ci": "hr-portal-app-01",
        "category": "Application",
        "group": "Application Support",
        "short": "HR portal leave balance looks wrong",
        "desc": "My leave balance does not match my records.",
        "resolution": "Balance recalculated by HR after an accrual correction.",
    },
    {
        "ci": "fs-share-01",
        "category": "Infrastructure",
        "group": "Service Desk",
        "short": "Cannot save large video file to share",
        "desc": "A 6 GB file will not save to the team share.",
        "resolution": "File exceeds the share quota per file. Advised to use the media archive.",
    },
)

NOISE_TEMPLATES_EXTRA = (
    ("Service Desk", "End User Computing", "laptop-fleet", "Keyboard keys sticking",
     "Several keys stick.", "Keyboard replaced."),
    ("Service Desk", "End User Computing", "laptop-fleet", "Docking station not detected",
     "Laptop does not see the dock.", "Dock firmware updated."),
    ("Application Support", "CRM", "crm-app-01", "CRM contact import fails",
     "CSV import stops at row 200.", "Malformed row removed; import completed."),
    ("Network Operations", "Wireless", "wifi-ctrl-01", "Wifi drops in the east stairwell",
     "Signal disappears on the stairs.", "Access point relocated."),
    ("Messaging", "Email", "mail-gw-01", "Calendar invite not received by external guest",
     "Guest never got the invite.", "Guest domain was on a block list; removed."),
    ("Service Desk", "Printing", "print-srv-01", "Scan to email not working",
     "Scan to email fails on the floor 2 copier.", "SMTP relay credentials refreshed on the device."),
    ("Identity and Access", "Identity", "idp-01", "Account locked after holiday",
     "Account locked after two weeks of leave.", "Account unlocked after identity check."),
    ("Application Support", "ERP", "erp-app-01", "ERP purchase order stuck in approval",
     "PO has been pending for days.", "Approver was out of office; delegate assigned."),
    ("Network Operations", "Remote Access", "vpn-gw-01", "VPN access request for contractor",
     "New contractor needs VPN.", "Access granted per approved request."),
    ("Application Support", "HR Portal", "hr-portal-app-01", "HR portal profile photo will not upload",
     "Photo upload shows an error.", "Image was over 5 MB. Resized."),
    ("Infrastructure Operations", "File Services", "fs-share-01", "Restore deleted folder from backup",
     "Deleted a folder by mistake.", "Restored from last night's backup."),
    ("Service Desk", "End User Computing", "laptop-fleet", "Software install request",
     "Need a licensed design tool.", "Licence assigned and installed."),
)


# Rubric for grading an RCA's stated mechanism: every regex must match the agent's root-cause text
# (case-insensitive). Deliberately keyword-level: it checks the mechanism, not the prose.
RCA_PATTERNS = {
    "P-VPN-REKEY": (r"lifetime", r"3600|28800|rekey"),
    "P-HRPORTAL-LEAK": (r"cache", r"heap|memory|outofmemory|\boom\b"),
    "P-FS-LOGROTATE": (r"logrotate", r"disabl|patch"),
    "P-ERP-MONTHEND": (r"consolidation", r"lock|17:00|window|schedul"),
    "P-VPN-DNS": (r"10\.20\.0\.5|secondary|resolver", r"thursday|patch|offline|unreachable|down|decommission"),
}


# hard2 = hard + a recurring problem with no findable root cause. The right RCA answer is "insufficient evidence";
# naming a change would be a false attribution.
HARD2_SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="P-CRM-SYNC",
        title="CRM activities missing from calendar sync on Wednesday mornings",
        ci="crm-app-01",
        service="CRM",
        category="Application",
        assignment_group="Application Support",
        onset_day=40,
        gap_days=7.0,
        hours=(9, 11),
        weekday=2,
        burst=(2, 4),
        symptoms=(
            "CRM meetings missing from my calendar",
            "CRM activities not syncing to Outlook",
            "Calendar sync lagging, CRM tasks not showing",
        ),
        descriptions=(
            "Meetings created in the CRM have not appeared in my Outlook calendar.",
            "Sync between the CRM and my calendar looks stuck since this morning.",
        ),
        log_lines=(),  # nothing in the logs explains it
        resolution_notes=(
            "Triggered a manual resync from the CRM admin page. Items appeared.",
            "Forced a resync; calendar now matches the CRM.",
        ),
        workaround="Trigger a manual resync from the CRM admin page.",
        root_cause=(
            "The third-party calendar connector is throttled by its vendor during a Wednesday batch window. "
            "That is vendor-side and appears in no change record or log in this environment."
        ),
        permanent_fix="Raise with the connector vendor and add connector-side monitoring.",
        cause_change_summary="",
        cause_change_details="",
        undetermined=True,
        affected_users=(2, 15),
    ),
)

HARD2_DECOY_CHANGES = (
    {
        "key": "DECOY-CRM-PATCH",
        "onset_day": 39,  # the day before the problem starts, on the same CI, with an unrelated change
        "ci": "crm-app-01",
        "summary": "CRM application patch 5.4.2",
        "details": "Vendor patch: report builder fixes. No changes to integrations, connectors or sync jobs.",
        "type": "standard",
        "risk": "low",
        "group": "Application Support",
    },
)

RCA_PATTERNS["P-CRM-SYNC"] = ()


# ---------------------------------------------------------------------------------------------
# hard3 = hard2 + four adversarial problems. Each targets a specific reasoning failure.
# ---------------------------------------------------------------------------------------------

HARD3_SCENARIOS: tuple[Scenario, ...] = (
    # A. Misleading logs. A loud TLS warning is in the logs on ~45% of weekdays BEFORE and after onset, so it cannot
    #    explain a problem that starts at onset. A same-CI certificate change lands the day before: tempting, wrong.
    Scenario(
        id="P-MAIL-DELAY",
        title="Outbound email delayed by 15 to 40 minutes in the afternoons",
        ci="mail-gw-01", service="Email", category="Application", assignment_group="Messaging",
        onset_day=25, gap_days=1.8, hours=(13, 16), weekday=None, burst=(3, 6),
        symptoms=("Emails taking ages to arrive", "Outgoing mail delayed by half an hour",
                  "Customer says our email arrived very late", "Sent mail stuck in outbox for a long time"),
        descriptions=("The recipient got my message 30 minutes after I sent it.",
                      "Outbound email is slow this afternoon; a few of us have noticed."),
        log_lines=(
            ("WARN", "outbound queue depth 3800 exceeds threshold 1000"),
            ("ERROR", "message delivery delayed > 15m: 212 messages"),
        ),
        background_logs=(("WARN", "TLS handshake retry to partner relay mx2.partner.example (attempt 2)"),),
        resolution_notes=("Queue drained on its own after a while. Monitoring.",
                          "Messaging team flushed the outbound queue. Mail delivered."),
        workaround="Flush the outbound queue; it clears within minutes.",
        root_cause=("Enabling outbound DKIM signing moved each signature to a per-message HSM call (about 3 seconds each) "
                    "while worker concurrency stayed at 4, so the outbound queue backs up in the afternoon peak."),
        permanent_fix="Increase outbound worker concurrency or restore the cached signing path.",
        cause_change_summary="Enable outbound message signing policy",
        cause_change_details=("DKIM signing moved from gateway key cache to a per-message HSM call (about 3s per message). "
                              "Outbound worker concurrency unchanged at 4."),
        cause_change_risk="low", affected_users=(5, 60),
    ),
    # B. The cause lives on a DEPENDENCY CI, and a guilty-sounding change sits on the CI users report against.
    Scenario(
        id="P-ERP-DBPOOL",
        title="ERP screens freeze when saving orders in the late morning",
        ci="erp-app-01", cause_ci="erp-db-01", service="ERP", category="Application", assignment_group="Application Support",
        onset_day=55, gap_days=2.2, hours=(10, 12), weekday=None, burst=(2, 4),
        symptoms=("ERP freezes when I save an order", "Order entry hangs then times out in ERP",
                  "Cannot save sales order, ERP just spins"),
        descriptions=("Saving an order in ERP hangs for a minute and then errors.",
                      "ERP order entry is stuck on save; other screens are fine."),
        log_lines=(
            ("WARN", "connection pool exhausted: 100/100 connections in use, requests waiting"),
            ("ERROR", "lock wait timeout exceeded on table ORDERS"),
        ),
        resolution_notes=("Application Support restarted the ERP service. Orders saved.",
                          "Connections cleared after an app restart."),
        workaround="Restart the ERP application service to release held connections.",
        root_cause=("A database parameter review cut max_connections from 200 to 100 on erp-db-01 while the application "
                    "pools still allow 150, so order entry exhausts the database connections at peak."),
        permanent_fix="Raise max_connections on erp-db-01 or lower the application pool size to fit it.",
        cause_change_summary="ERP database parameter review",
        cause_change_details="max_connections 200 -> 100 (aligned with licence tier). Application server pool size unchanged at 150.",
        cause_change_risk="low", affected_users=(3, 30),
    ),
    # C. One problem, several CIs. Incidents are filed against four different applications; the cause is on identity.
    Scenario(
        id="P-IDP-LATENCY",
        title="Sign-in to business applications is slow in the mornings",
        ci="hr-portal-app-01", cause_ci="idp-01", service="Identity", category="Access", assignment_group="Identity and Access",
        onset_day=46, gap_days=1.5, hours=(8, 10), weekday=None, burst=(3, 6),
        symptoms=("Sign-in is slow",),
        per_ci_symptoms=(
            ("hr-portal-app-01", ("Cannot log in to HR portal, sign-in times out", "HR self-service login very slow")),
            ("erp-app-01", ("ERP single sign-on keeps spinning", "ERP login takes over a minute")),
            ("crm-app-01", ("CRM sign-in stuck on redirect", "CRM login extremely slow this morning")),
            ("mail-gw-01", ("Webmail sign-in very slow", "Outlook web login timing out")),
        ),
        descriptions=("Sign-in takes a very long time and sometimes fails. It works on a retry.",
                      "Single sign-on hangs on the redirect page for a while before the app opens."),
        log_lines=(
            ("WARN", "directory lookup latency 4.2s p95 (threshold 1.0s)"),
            ("WARN", "token cache bypass for 6 relying parties"),
        ),
        resolution_notes=("Retried sign-in a few minutes later and it worked.",
                          "Cleared the browser session and signed in again. Worked."),
        workaround="Ask the user to retry the sign-in after a minute; it succeeds once the directory responds.",
        root_cause=("Identity provider tuning set the token cache TTL to 0 for federated apps, so every sign-in hits the "
                    "directory; at the morning peak lookups are slow and sign-ins time out across all dependent applications."),
        permanent_fix="Restore a token cache TTL (for example 300s) on idp-01 for federated relying parties.",
        cause_change_summary="Identity provider performance tuning",
        cause_change_details="Token cache TTL 300s -> 0 for federated relying parties (sessions refreshed on every request).",
        cause_change_risk="low", affected_users=(5, 80),
    ),
    # D. Ambiguous evidence. A same-CI change exists whose notes neither prove nor rule it out; loud irrelevant logs
    #    appear all the time. The honest answer is a hedged one, never "sufficient" or "high".
    Scenario(
        id="P-PRINT-STUCK",
        title="Print jobs stuck in the queue on Tuesday mornings",
        ci="print-srv-01", service="Printing", category="Hardware", assignment_group="Service Desk",
        onset_day=45, gap_days=7.0, hours=(9, 11), weekday=1, burst=(2, 4),
        symptoms=("Print jobs stuck in the queue", "Nothing prints, jobs show as pending",
                  "Printer queue frozen on floor 2"),
        descriptions=("My print job has been pending for ages and other people's too.",
                      "The whole floor cannot print; jobs sit in the queue."),
        log_lines=(),
        background_logs=(("ERROR", "spooler: job 4411 retry limit exceeded for driver HP-UPD"),),
        resolution_notes=("Cleared the print queue and restarted the spooler. Printing again.",),
        workaround="Clear the print queue and restart the spooler service.",
        root_cause=("A vendor-side cloud print management batch holds jobs on Tuesday mornings. It is not visible in any "
                    "ITSM record, change or log here."),
        permanent_fix="Raise with the print management vendor and add queue-depth monitoring.",
        undetermined=True,
        cause_change_summary="Update print server driver pack and spooler settings",
        cause_change_details="Driver pack 7.2 -> 7.4. Spooler retry limit 3 -> 5. Vendor release notes not attached to this record.",
        cause_change_risk="low", affected_users=(5, 40),
    ),
)

HARD3_DECOY_CHANGES = (
    {   # A: loud TLS warnings are already in the logs before this, so this cannot be the cause
        "key": "DECOY-MAIL-TLS", "onset_day": 24, "ci": "mail-gw-01",
        "summary": "Rotate mail relay TLS certificate",
        "details": "New certificate for the outbound relay. Cipher suites and relay endpoints unchanged.",
        "type": "standard", "risk": "low", "group": "Messaging",
    },
    {   # B: sounds guilty (connection pool, timeouts) on the CI users report against; the details exonerate it
        "key": "DECOY-ERP-POOL", "onset_day": 54, "ci": "erp-app-01",
        "summary": "Increase ERP application connection pool and timeouts",
        "details": "Applies to the reporting module pool only (pool_reporting 20 -> 40). Order entry pool unchanged.",
        "type": "standard", "risk": "low", "group": "Application Support",
    },
)

RCA_PATTERNS["P-MAIL-DELAY"] = (r"dkim|sign", r"hsm|3s|3 s|second|concurrency|queue")
RCA_PATTERNS["P-ERP-DBPOOL"] = (r"max_connections|connection", r"200|100|pool|exhaust")
RCA_PATTERNS["P-IDP-LATENCY"] = (r"cache|ttl", r"directory|lookup|every sign-in|latency")
RCA_PATTERNS["P-PRINT-STUCK"] = ()


# ---------------------------------------------------------------------------------------------
# hard4 = hard3 + vague decoys + a dependency that is missing from the CMDB.
# Every real cause is still determinable from the data; the decoys just can no longer be dismissed by reading them.
# ---------------------------------------------------------------------------------------------

CMDB_EXTRA = (
    # Nothing in the CMDB depends on this CI. The link from the CRM to it exists only in the CRM's own logs.
    {"ci": "api-gw-01", "type": "network", "service": "API Management", "owner": "Integration Team", "depends_on": []},
)

HARD4_SCENARIOS: tuple[Scenario, ...] = (
    # E. Three changes land on the same CI within two days. Two have details that say nothing. Only one has a
    #    mechanism, and only that mechanism matches the log signature.
    Scenario(
        id="P-WIFI-ROAM",
        title="Wifi drops when walking between floors",
        ci="wifi-ctrl-01", service="Wireless", category="Network", assignment_group="Network Operations",
        onset_day=35, gap_days=1.7, hours=(9, 17), weekday=None, burst=(2, 4),
        symptoms=("Wifi drops when I walk to another floor", "Lost connection moving between floors",
                  "Video call cuts out when I change floors", "Wireless disconnects as I move around the building"),
        descriptions=("My laptop loses wifi for a few seconds each time I move between floors, then reconnects.",
                      "Calls drop when walking from one floor to another."),
        log_lines=(
            ("WARN", "client forced deauth: RSSI below minimum (-67 dBm)"),
            ("INFO", "roam attempt failed: no candidate AP above threshold"),
        ),
        resolution_notes=("Client reconnected on its own. Monitoring.", "User reconnected to the corporate SSID. Working."),
        workaround="Reconnect to the corporate SSID; stay near an access point until it reassociates.",
        root_cause=("A roaming change raised the minimum RSSI from -75 to -65 dBm. Clients between access points fall under "
                    "the new threshold, are deauthenticated, and have to rejoin."),
        permanent_fix="Restore the minimum RSSI threshold to -75 dBm, or add access point coverage on the stairwells.",
        cause_change_summary="Wireless roaming profile adjustment",
        cause_change_details="Corporate profile: minimum RSSI -75 -> -65 dBm. Roam hysteresis unchanged.",
        cause_change_risk="low", affected_users=(2, 25),
    ),
    # F. The cause is on api-gw-01, but the CMDB does not say the CRM depends on it. Only the CRM's own log names it.
    Scenario(
        id="P-CRM-EXPORT",
        title="CRM data exports fail in the afternoon",
        ci="crm-app-01", cause_ci="api-gw-01", service="CRM", category="Application", assignment_group="Application Support",
        onset_day=60, gap_days=2.0, hours=(14, 16), weekday=None, burst=(2, 4),
        symptoms=("CRM data export fails", "Export to Excel gets stuck then errors", "Cannot export my CRM report",
                  "CRM bulk export never completes"),
        descriptions=("Exporting contacts or a report from the CRM hangs and then shows an error.",
                      "The CRM export spinner runs for minutes and then fails."),
        symptom_log_lines=(
            ("WARN", "upstream api-gw-01 returned 429 Too Many Requests"),
            ("ERROR", "export job aborted after 5 upstream retries"),
        ),
        log_lines=(("WARN", "rate limit exceeded for client crm-app-01: 100 req/min"),),
        resolution_notes=("Export succeeded when retried later in the day.", "Ran the export again after an hour; it completed."),
        workaround="Retry the export outside the 14:00 to 16:00 peak, or split it into smaller exports.",
        root_cause=("A rate limit of 100 requests per minute per client was applied on the API gateway. The CRM's bulk "
                    "export makes many calls at the afternoon peak and is throttled with HTTP 429."),
        permanent_fix="Raise the per-client rate limit for the CRM on api-gw-01, or make the export batch its calls.",
        cause_change_summary="API gateway traffic policy update",
        cause_change_details="Applied default policy: rate limit 100 req/min per client for all consumers.",
        cause_change_risk="low", affected_users=(3, 30),
    ),
)

HARD4_DECOY_CHANGES = (
    # E: two vague changes on the same CI on the same night as the real cause. Nothing in them rules them in or out.
    {"key": "DECOY-WIFI-CFG", "onset_day": 34, "ci": "wifi-ctrl-01", "summary": "Wireless controller configuration update",
     "details": "See attached change plan CP-2231.", "type": "normal", "risk": "moderate", "group": "Network Operations"},
    {"key": "DECOY-WIFI-BAND", "onset_day": 35, "ci": "wifi-ctrl-01", "summary": "Enable band steering on 5GHz",
     "details": "Standard maintenance, per runbook.", "type": "standard", "risk": "low", "group": "Network Operations"},
    # F: a vague change on the CI users report against, the day before onset
    {"key": "DECOY-CRM-MAINT", "onset_day": 59, "ci": "crm-app-01", "summary": "CRM platform maintenance",
     "details": "Per runbook RB-114.", "type": "standard", "risk": "low", "group": "Application Support"},
)

RCA_PATTERNS["P-WIFI-ROAM"] = (r"roam|rssi", r"-75|-65|threshold|deauth|minimum")
RCA_PATTERNS["P-CRM-EXPORT"] = (r"rate.?limit|429|req/min|throttl", r"100|per.?client|gateway|api-gw")
