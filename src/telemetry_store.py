r"""
Ginger Tracker Persistent Storage Layer

Guarantees 100% data persistence even if C:\ginger\LOG is purged or wiped by cleanup scripts.
Calculates Philippine Standard Time (PHT, UTC+8) working days (10:00 PM to 09:59 PM BST = 1 working day),
bi-monthly payroll cutoffs (1st-15th & 16th-last day), and tracks pushback / recheck submission iterations.
Supports full multi-role identification (Labeler, Checker, Reviewer, Judger, Filterer) and cross-drive auto-detection.
"""

import os
import sys
import re
import json
import time
import calendar
from datetime import datetime, date, timedelta
from functools import lru_cache
import threading

if getattr(sys, "frozen", False):
    PROJECT_ROOT = os.path.dirname(os.path.abspath(sys.executable))
else:
    PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.path.join(PROJECT_ROOT, "GingerTracker_data")
MASTER_SUBMISSIONS_FILE = os.path.join(DEFAULT_DATA_DIR, "submissions_master.json")
SHIFT_SESSIONS_FILE = os.path.join(DEFAULT_DATA_DIR, "shift_sessions.json")
CONFIG_FILE = os.path.join(DEFAULT_DATA_DIR, "config.json")


def _get_cached_ginger_root():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                dat = json.load(f)
                return dat.get("ginger_root")
        except Exception:
            pass
    return None


def _save_cached_ginger_root(path):
    try:
        os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)
        dat = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    dat = json.load(f)
            except Exception:
                dat = {}
        dat["ginger_root"] = path
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(dat, f, indent=2)
    except Exception:
        pass


def find_ginger_root():
    r"""
    Auto-detects the Ginger GIS client installation directory across all drives:
    1. Checks running processes for ginger executable path.
    2. Checks config file data/config.json if previously saved.
    3. Scans all available Windows drive letters for \ginger or \Ginger.
    4. Falls back to C:\ginger.
    """
    try:
        import psutil
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                pname = (proc.info.get("name") or "").lower()
                if "ginger" in pname and not any(
                    x in pname for x in ("python", "tracker", "counter", "hud", "dashboard", "telemetry")
                ):
                    exe = proc.info.get("exe")
                    if exe and os.path.isfile(exe):
                        pdir = os.path.dirname(exe)
                        if os.path.isdir(os.path.join(pdir, "LOG")) or os.path.isdir(os.path.join(pdir, "user")):
                            _save_cached_ginger_root(pdir)
                            return pdir
            except Exception:
                continue
    except Exception:
        pass

    cached = _get_cached_ginger_root()
    if cached and os.path.isdir(cached):
        return cached

    candidate_subpaths = [
        "ginger",
        "Ginger",
        "Program Files\\Ginger",
        "Program Files (x86)\\Ginger",
        "Apps\\ginger",
    ]
    drives = []
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            drive_path = f"{letter}:\\"
            if os.path.exists(drive_path):
                drives.append(drive_path)
    else:
        drives = ["/"]

    for d in drives:
        for sub in candidate_subpaths:
            candidate = os.path.join(d, sub)
            if os.path.isdir(candidate):
                log_dir = os.path.join(candidate, "LOG")
                user_dir = os.path.join(candidate, "user")
                if os.path.isdir(log_dir) or os.path.isdir(user_dir):
                    _save_cached_ginger_root(candidate)
                    return candidate

    return "C:\\ginger"


ROLE_MAP = {
    "0": "Labeler",
    "1": "Checker",
    "2": "Reviewer",
    "3": "Judger",
    "4": "Filterer",
}


@lru_cache(maxsize=64)
def normalize_role(raw_role):
    """Normalizes role codes or strings to canonical role names."""
    if not raw_role:
        return "Unknown"
    s = str(raw_role).strip()
    if s in ROLE_MAP:
        return ROLE_MAP[s]
    s_cap = s.capitalize()
    if s_cap in ("Labeler", "Checker", "Reviewer", "Judger", "Filterer"):
        return s_cap
    s_low = s.lower()
    if "filter" in s_low:
        return "Filterer"
    if "check" in s_low:
        return "Checker"
    if "label" in s_low:
        return "Labeler"
    if "judge" in s_low:
        return "Judger"
    if "review" in s_low:
        return "Reviewer"
    return f"Role-{s}"


def bd_to_ph_datetime(bd_ts_str):
    """
    Converts Bangladesh Standard Time (BST, UTC+6) string to Philippine Time (PHT, UTC+8).
    PHT is exactly 2 hours ahead of BST.
    Example: 2026-10-28 22:30:00 BST -> 2026-10-29 00:30:00 PHT.
    """
    if not bd_ts_str or bd_ts_str == "unknown":
        return None, None
    clean_ts = bd_ts_str.strip()
    try:
        if "." in clean_ts:
            bd_dt = datetime.strptime(clean_ts, "%Y-%m-%d %H:%M:%S.%f")
        else:
            bd_dt = datetime.strptime(clean_ts, "%Y-%m-%d %H:%M:%S")
    except Exception:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})", clean_ts)
        if m:
            bd_dt = datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6)),
            )
        else:
            return None, None
    ph_dt = bd_dt + timedelta(hours=2)
    ph_date_str = ph_dt.strftime("%Y-%m-%d")
    return ph_dt, ph_date_str


def get_current_ph_working_day():
    """Returns the current Philippine working day date string (YYYY-MM-DD)."""
    now_bd = datetime.now()
    now_ph = now_bd + timedelta(hours=2)
    return now_ph.strftime("%Y-%m-%d")


@lru_cache(maxsize=512)
def get_cutoff_metadata(ph_date_str):
    """
    Determines the bi-monthly cut-off metadata for a given Philippine working day.
    Cutoff 1: Days 1 to 15 of the month.
    Cutoff 2: Days 16 to the last day of the month.
    """
    try:
        parts = ph_date_str.split("-")
        year = int(parts[0])
        month = int(parts[1])
        day = int(parts[2])
    except Exception:
        return "Unknown", "Unknown", "Unknown", "Unknown"

    _, last_day = calendar.monthrange(year, month)
    m_name = calendar.month_abbr[month]

    if day <= 15:
        cutoff_id = f"{year:04d}-{month:02d}-C1"
        start_date = f"{year:04d}-{month:02d}-01"
        end_date = f"{year:04d}-{month:02d}-15"
        label = f"{year:04d} {m_name} (01 {m_name} - 15 {m_name})"
    else:
        cutoff_id = f"{year:04d}-{month:02d}-C2"
        start_date = f"{year:04d}-{month:02d}-16"
        end_date = f"{year:04d}-{month:02d}-{last_day:02d}"
        label = f"{year:04d} {m_name} (16 {m_name} - {last_day:02d} {m_name})"

    return cutoff_id, start_date, end_date, label


@lru_cache(maxsize=512)
def get_bd_interval_for_ph_date(ph_date_str):
    """
    Returns the human-readable Bangladesh time window for this Philippine working day.
    e.g. for 2026-10-29 PHT: '2026-10-28 10:00 PM to 2026-10-29 09:59 PM BST'
    """
    try:
        parts = [int(p) for p in ph_date_str.split("-")]
        cur_d = date(parts[0], parts[1], parts[2])
        prev_d = cur_d - timedelta(days=1)
        return f"{prev_d.strftime('%Y-%m-%d')} 10:00 PM to {cur_d.strftime('%Y-%m-%d')} 09:59 PM BST"
    except Exception:
        return f"{ph_date_str} (10:00 PM to 09:59 PM BST)"


class MasterTelemetryDatabase:
    r"""
    Permanent append-only ledger of verified Ginger submissions.
    Ensures complete independence from C:\ginger\LOG file deletions.
    """

    def __init__(self, data_file=MASTER_SUBMISSIONS_FILE):
        self.data_file = data_file
        self.lock = threading.RLock()
        self.submissions = []
        self.sub_keys = set()
        self.task_history = {}
        self.submissions_by_version = {}
        self._dirty = False
        self._cutoffs_cache_key = None
        self._cutoffs_cache = None
        self.os_dir = os.path.dirname(os.path.abspath(data_file))
        os.makedirs(self.os_dir, exist_ok=True)
        self.purged_file = os.path.join(self.os_dir, "purged_ranges.json")
        self.purged_ranges = []
        self._load_purged_ranges()
        self.load()

    def _load_purged_ranges(self):
        if os.path.exists(self.purged_file):
            try:
                with open(self.purged_file, "r", encoding="utf-8") as f:
                    self.purged_ranges = json.load(f)
            except Exception:
                self.purged_ranges = []
        else:
            self.purged_ranges = []

    def _save_purged_ranges(self):
        try:
            with open(self.purged_file, "w", encoding="utf-8") as f:
                json.dump(self.purged_ranges, f, indent=2)
        except Exception:
            pass

    def is_purged(self, raw_sub):
        ts_bd = raw_sub.get("timestamp", "")
        ph_dt, ph_date = bd_to_ph_datetime(ts_bd)
        sub_d = ts_bd[:10] if ts_bd else ""
        for r in self.purged_ranges:
            s_d = r.get("start", "")
            e_d = r.get("end", "")
            purged_at = r.get("purged_at", "")
            if s_d and e_d:
                if (s_d <= (ph_date or "") <= e_d) or (s_d <= sub_d <= e_d):
                    if not purged_at or ts_bd <= purged_at:
                        return True
        return False

    def _make_key(self, s):
        return (
            str(s.get("task_id", "")),
            str(s.get("shp_version", "")),
            str(s.get("user_id", "")),
            str(s.get("timestamp", "")),
        )

    def _make_task_version_keys(self, s):
        """
        Returns matching keys for a task submission version:
        1. (task_id, shp_version) if task_id exists
        2. (task_name, shp_version) if task_name exists
        """
        keys = []
        shp = str(s.get("shp_version", "0"))
        tid = str(s.get("task_id") or "").strip()
        tn = str(s.get("task_name") or "").strip()
        if tid and tid != "0":
            keys.append((tid, shp))
        if tn:
            keys.append((tn, shp))
        return keys

    def load(self):
        with self.lock:
            if not os.path.exists(self.data_file):
                self.submissions = []
                self.sub_keys = set()
                self.task_history = {}
                self.submissions_by_version = {}
                return

            try:
                with open(self.data_file, "r", encoding="utf-8") as f:
                    self.submissions = json.load(f)
            except Exception:
                self.submissions = []

            self.sub_keys = set()
            self.task_history = {}
            self.submissions_by_version = {}
            clean_submissions = []
            needs_save = False

            for s in self.submissions:
                v_keys = self._make_task_version_keys(s)
                existing = None
                for vk in v_keys:
                    if vk in self.submissions_by_version:
                        existing = self.submissions_by_version[vk]
                        break

                if existing is not None:
                    needs_save = True
                    s_ts = s.get("timestamp", "")
                    ex_ts = existing.get("timestamp", "")
                    if s_ts >= ex_ts:
                        existing["timestamp"] = s_ts
                        existing["end_timestamp"] = s.get("end_timestamp", existing.get("end_timestamp", ""))
                        existing["worktime_seconds"] = max(
                            existing.get("worktime_seconds", 0),
                            s.get("worktime_seconds", 0),
                        )
                        if s.get("comment_version"):
                            existing["comment_version"] = s["comment_version"]
                        for f_key in (
                            "features_total",
                            "features_added",
                            "features_deleted",
                            "features_modified",
                            "comments_added",
                            "comments_deleted",
                        ):
                            if f_key in s:
                                existing[f_key] = s[f_key]
                        if s.get("user_id") and not existing.get("user_id"):
                            existing["user_id"] = s["user_id"]
                    else:
                        existing["worktime_seconds"] = max(
                            existing.get("worktime_seconds", 0),
                            s.get("worktime_seconds", 0),
                        )
                    for vk in v_keys:
                        self.submissions_by_version[vk] = existing
                    continue

                k = self._make_key(s)
                self.sub_keys.add(k)
                for vk in v_keys:
                    self.submissions_by_version[vk] = s

                tid = str(s.get("task_id") or "")
                if tid and tid != "0":
                    if tid not in self.task_history:
                        self.task_history[tid] = []
                    self.task_history[tid].append(s)

                if (not s.get("timestamp") or s.get("timestamp") == "unknown") and s.get("end_timestamp"):
                    s["timestamp"] = s["end_timestamp"]
                    try:
                        ph_dt, ph_d = bd_to_ph_datetime(s["timestamp"])
                        if ph_d:
                            s["ph_date"] = ph_d
                            s["pht_date"] = ph_d
                            c_id, _, _, _ = get_cutoff_metadata(ph_d)
                            s["cutoff_id"] = c_id
                    except Exception:
                        pass
                    needs_save = True

                if not s.get("task_name") and tid and tid != "0":
                    s["task_name"] = f"Task #{tid[-8:]}" if len(tid) >= 8 else f"Task #{tid}"
                    needs_save = True

                if "task_category" not in s:
                    cmt_v = int(s.get("comment_version") or 0)
                    iter_num = s.get("submission_iteration", 1)
                    if s.get("is_pushback") or cmt_v > 0 or iter_num > 1:
                        s["task_category"] = "Pushback"
                        if not s.get("pushback_badge") or s.get("pushback_badge") == "Initial Submission":
                            s["pushback_badge"] = f"Pushback (v{s.get('shp_version', '?')})"
                    else:
                        s["task_category"] = "New"
                        if not s.get("pushback_badge") or s.get("pushback_badge") == "Initial Submission":
                            s["pushback_badge"] = "New Map"
                    s["is_reviewed"] = False
                    s["is_reported"] = False
                    needs_save = True

                clean_submissions.append(s)

            self.submissions = clean_submissions

            if needs_save:
                try:
                    with open(self.data_file, "w", encoding="utf-8") as f:
                        json.dump(self.submissions, f, indent=2, ensure_ascii=False)
                except Exception:
                    pass

    def save(self, force=False):
        """Thread-safe atomic save with dirty guard and retry for Windows file locks."""
        with self.lock:
            if not force and not self._dirty:
                return
            tmp_file = f"{self.data_file}.tmp"
            try:
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(self.submissions, f, indent=2, ensure_ascii=False)

                saved = False
                for attempt in range(5):
                    try:
                        if os.path.exists(self.data_file):
                            os.replace(tmp_file, self.data_file)
                        else:
                            os.rename(tmp_file, self.data_file)
                        saved = True
                        self._dirty = False
                        break
                    except PermissionError:
                        time.sleep(0.04 * (2 ** attempt))
                    except Exception:
                        break

                if not saved and os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass
            except Exception:
                if os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass

    def ingest_submission(self, raw_sub):
        """
        Ingests a verified submission record.
        If a submission with the same task_id/name and shp_version is already present
        (e.g. software update re-download), updates the existing record in place
        without creating a new submission or incrementing iteration.
        Computes PHT working day, cutoff ID, canonical role, and annotates pushback status.
        """
        if self.is_purged(raw_sub):
            return False

        with self.lock:
            v_keys = self._make_task_version_keys(raw_sub)
            existing = None
            for vk in v_keys:
                if vk in self.submissions_by_version:
                    existing = self.submissions_by_version[vk]
                    break

            if existing is not None:
                r_ts = raw_sub.get("timestamp", "")
                ex_ts = existing.get("timestamp", "")
                if r_ts >= ex_ts:
                    existing["timestamp"] = r_ts
                    existing["end_timestamp"] = raw_sub.get("end_timestamp", existing.get("end_timestamp", ""))
                    existing["worktime_seconds"] = max(
                        existing.get("worktime_seconds", 0),
                        raw_sub.get("worktime_seconds", 0),
                    )
                    if raw_sub.get("comment_version"):
                        existing["comment_version"] = raw_sub["comment_version"]
                    for f_key in (
                        "features_total",
                        "features_added",
                        "features_deleted",
                        "features_modified",
                        "comments_added",
                        "comments_deleted",
                    ):
                        if f_key in raw_sub:
                            existing[f_key] = raw_sub[f_key]
                    if raw_sub.get("user_id") and not existing.get("user_id"):
                        existing["user_id"] = raw_sub["user_id"]
                else:
                    existing["worktime_seconds"] = max(
                        existing.get("worktime_seconds", 0),
                        raw_sub.get("worktime_seconds", 0),
                    )
                for vk in v_keys:
                    self.submissions_by_version[vk] = existing
                return False

            k = self._make_key(raw_sub)
            if k in self.sub_keys:
                return False
            if self.is_purged(raw_sub):
                return False

            ts_bd = raw_sub.get("timestamp", "")
            if (not ts_bd or ts_bd == "unknown") and raw_sub.get("end_timestamp"):
                ts_bd = raw_sub["end_timestamp"]
                raw_sub["timestamp"] = ts_bd
            ph_dt, ph_date = bd_to_ph_datetime(ts_bd)
            if not ph_date:
                ph_date = date.today().strftime("%Y-%m-%d")
            cutoff_id, start_d, end_d, cutoff_lbl = get_cutoff_metadata(ph_date)

            tid = str(raw_sub.get("task_id", ""))
            if not raw_sub.get("task_name") and tid and tid != "0":
                raw_sub["task_name"] = f"Task #{tid[-8:]}" if len(tid) >= 8 else f"Task #{tid}"
            prev_subs = self.task_history.get(tid, []) if tid and tid != "0" else []
            iteration = len(prev_subs) + 1

            task_cat = raw_sub.get("task_category")
            rev_name = raw_sub.get("reviewer_name", "")
            if rev_name == "0":
                rev_name = ""
            former_checker = raw_sub.get("former_checker_name", "")
            if former_checker == "0":
                former_checker = ""
            judger_name = raw_sub.get("judger_name", "")
            if judger_name == "0":
                judger_name = ""
            qc_eval = raw_sub.get("qc_evaluator", "")
            if not qc_eval:
                if rev_name:
                    qc_eval = rev_name
                elif former_checker:
                    qc_eval = former_checker
                elif judger_name:
                    qc_eval = judger_name
                else:
                    qc_eval = "-"

            is_rev = bool(raw_sub.get("is_reviewed") or rev_name)
            is_rep = bool(raw_sub.get("is_reported"))
            cmt_v = int(raw_sub.get("comment_version") or 0)
            is_push = bool(raw_sub.get("is_pushback") or cmt_v > 0 or iteration > 1)

            if not task_cat:
                if is_rep:
                    task_cat = "Reported"
                elif is_rev:
                    task_cat = "Reviewed"
                elif is_push:
                    task_cat = "Pushback"
                else:
                    task_cat = "New"

            enriched = dict(raw_sub)
            enriched["role"] = normalize_role(enriched.get("role", "Checker"))
            enriched["ph_working_day"] = ph_date
            enriched["cutoff_id"] = cutoff_id
            enriched["cutoff_label"] = cutoff_lbl
            enriched["submission_iteration"] = iteration
            enriched["task_category"] = task_cat
            enriched["reviewer_name"] = rev_name
            enriched["former_checker_name"] = former_checker
            enriched["judger_name"] = judger_name
            enriched["qc_evaluator"] = qc_eval
            enriched["is_reviewed"] = is_rev
            enriched["is_reported"] = is_rep
            enriched["is_pushback"] = is_push

            if task_cat == "Reported":
                enriched["pushback_badge"] = "Reported Map"
            elif task_cat == "Reviewed":
                enriched["pushback_badge"] = f"Reviewed ({rev_name or 'Senior'})"
            elif is_push:
                if former_checker:
                    enriched["pushback_badge"] = f"Pushback ({former_checker})"
                elif iteration > 1 and prev_subs:
                    prev_sub = prev_subs[-1]
                    enriched["pushback_prev_user"] = prev_sub.get("user_id", "")
                    enriched["pushback_prev_shp"] = prev_sub.get("shp_version", "")
                    enriched["pushback_badge"] = (
                        f"Pushback #{iteration} "
                        f"(v{prev_sub.get('shp_version', '?')}->v{raw_sub.get('shp_version', '?')})"
                    )
                else:
                    enriched["pushback_badge"] = (
                        f"Pushback (v{raw_sub.get('shp_version', '?')}, cmt:{raw_sub.get('comment_version', '0')})"
                    )
            else:
                enriched["pushback_badge"] = "New Map"

            self.sub_keys.add(k)
            for vk in v_keys:
                self.submissions_by_version[vk] = enriched
            self.submissions.append(enriched)
            self._dirty = True
            self._cutoffs_cache_key = None
            if tid and tid != "0":
                if tid not in self.task_history:
                    self.task_history[tid] = []
                self.task_history[tid].append(enriched)

        return True

    def re_enrich_categories(self, task_metadata=None, reported_tasks=None):
        """Re-enriches any existing submission records with task_metadata and reported_tasks."""
        task_metadata = task_metadata or {}
        reported_tasks = reported_tasks or set()
        updated = 0
        with self.lock:
            for s in self.submissions:
                tn = s.get("task_name", "")
                tid = str(s.get("task_id", ""))
                cmt_v = int(s.get("comment_version") or 0)
                sub_iter = s.get("submission_iteration", 1)

                meta = task_metadata.get(tn) or task_metadata.get(tid) or {}

                if (not s.get("timestamp") or s.get("timestamp") == "unknown") and s.get("end_timestamp"):
                    s["timestamp"] = s["end_timestamp"]
                    try:
                        ph_dt, ph_d = bd_to_ph_datetime(s["timestamp"])
                        if ph_d:
                            s["ph_date"] = ph_d
                            s["pht_date"] = ph_d
                            c_id, _, _, _ = get_cutoff_metadata(ph_d)
                            s["cutoff_id"] = c_id
                    except Exception:
                        pass
                    updated += 1

                meta_tn = meta.get("task_name")
                if (not tn or tn.startswith("Task #")) and meta_tn:
                    s["task_name"] = meta_tn
                    tn = meta_tn
                    updated += 1

                rev_name = meta.get("reviewer_name", "") or s.get("reviewer_name", "")
                if rev_name == "0":
                    rev_name = ""
                rev_id = meta.get("reviewer_id", "")
                if rev_id == "0":
                    rev_id = ""
                former_checker = meta.get("former_checker_name", "") or s.get("former_checker_name", "")
                if former_checker == "0":
                    former_checker = ""
                judger_name = meta.get("judger_name", "") or s.get("judger_name", "")
                if judger_name == "0":
                    judger_name = ""
                sub_cnt = int(meta.get("submission_count") or 1)

                is_rep = bool(tn in reported_tasks or tid in reported_tasks or s.get("is_reported", False))
                is_rev = bool(rev_name or rev_id or s.get("is_reviewed", False))
                is_push = bool(cmt_v > 0 or sub_cnt >= 2 or sub_iter > 1 or s.get("is_pushback", False))

                if is_rep:
                    cat = "Reported"
                elif is_rev:
                    cat = "Reviewed"
                elif is_push:
                    cat = "Pushback"
                else:
                    cat = "New"

                if rev_name:
                    qc_eval = rev_name
                elif former_checker:
                    qc_eval = former_checker
                elif judger_name:
                    qc_eval = judger_name
                else:
                    qc_eval = "-"

                badge = s.get("pushback_badge", "")
                needs_badge_update = (
                    (cat == "Reported" and badge != "Reported Map")
                    or (cat == "Reviewed" and not badge.startswith("Reviewed"))
                    or (cat == "Pushback" and former_checker and badge != f"Pushback ({former_checker})")
                    or (cat == "New" and badge != "New Map")
                )

                if (
                    s.get("task_category") != cat
                    or (rev_name and s.get("reviewer_name") != rev_name)
                    or (former_checker and s.get("former_checker_name") != former_checker)
                    or (judger_name and s.get("judger_name") != judger_name)
                    or s.get("qc_evaluator") != qc_eval
                    or needs_badge_update
                ):
                    s["task_category"] = cat
                    s["reviewer_name"] = rev_name
                    s["former_checker_name"] = former_checker
                    s["judger_name"] = judger_name
                    s["qc_evaluator"] = qc_eval
                    s["is_reviewed"] = is_rev
                    s["is_reported"] = is_rep
                    s["is_pushback"] = is_push

                    if cat == "Reported":
                        s["pushback_badge"] = "Reported Map"
                    elif cat == "Reviewed":
                        s["pushback_badge"] = f"Reviewed ({rev_name or 'Senior'})"
                    elif is_push:
                        if former_checker:
                            s["pushback_badge"] = f"Pushback ({former_checker})"
                        else:
                            s["pushback_badge"] = s.get("pushback_badge") or f"Pushback (v{s.get('shp_version', '?')})"
                    else:
                        s["pushback_badge"] = "New Map"
                    updated += 1

            if updated > 0:
                self._dirty = True
                self.save()
        return updated

    def ingest_batch(self, raw_subs_list):
        """Ingests a list of submissions and saves once."""
        added = 0
        for s in raw_subs_list:
            if s.get("is_verified", True) or s.get("is_verified_submission", True):
                if self.ingest_submission(s):
                    added += 1
        if added > 0:
            self.save()
        return added

    def purge_date_range(self, start_date_str, end_date_str):
        r"""
        Permanently purges submissions within the specified date range from our database.
        Leaves C:\ginger\LOG 100% untouched.
        Records the purged range so scan_logs will never re-ingest them from Ginger's log.
        """
        purged_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            kept = []
            purged_count = 0
            for s in self.submissions:
                ts = s.get("timestamp", "")
                ph_d = s.get("ph_working_day", "")
                sub_d = ts[:10]
                if (start_date_str <= ph_d <= end_date_str) or (start_date_str <= sub_d <= end_date_str):
                    if ts <= purged_at:
                        purged_count += 1
                        continue
                kept.append(s)

            self.submissions = kept
            self.sub_keys = set()
            self.task_history = {}
            self.submissions_by_version = {}
            needs_save = False

            for s in self.submissions:
                v_keys = self._make_task_version_keys(s)
                for vk in v_keys:
                    self.submissions_by_version[vk] = s
                k = self._make_key(s)
                self.sub_keys.add(k)
                tid = str(s.get("task_id") or "")
                if tid and tid != "0":
                    if tid not in self.task_history:
                        self.task_history[tid] = []
                    self.task_history[tid].append(s)

                if (not s.get("timestamp") or s.get("timestamp") == "unknown") and s.get("end_timestamp"):
                    s["timestamp"] = s["end_timestamp"]
                    try:
                        ph_dt, ph_d = bd_to_ph_datetime(s["timestamp"])
                        if ph_d:
                            s["ph_date"] = ph_d
                            s["pht_date"] = ph_d
                            c_id, _, _, _ = get_cutoff_metadata(ph_d)
                            s["cutoff_id"] = c_id
                    except Exception:
                        pass
                    needs_save = True

                if not s.get("task_name") and tid and tid != "0":
                    s["task_name"] = f"Task #{tid[-8:]}" if len(tid) >= 8 else f"Task #{tid}"
                    needs_save = True

                if "task_category" not in s:
                    cmt_v = int(s.get("comment_version") or 0)
                    iter_num = s.get("submission_iteration", 1)
                    if s.get("is_pushback") or cmt_v > 0 or iter_num > 1:
                        s["task_category"] = "Pushback"
                        if not s.get("pushback_badge") or s.get("pushback_badge") == "Initial Submission":
                            s["pushback_badge"] = f"Pushback (v{s.get('shp_version', '?')})"
                    else:
                        s["task_category"] = "New"
                        if not s.get("pushback_badge") or s.get("pushback_badge") == "Initial Submission":
                            s["pushback_badge"] = "New Map"
                    s["is_reviewed"] = False
                    s["is_reported"] = False
                    needs_save = True

            if needs_save:
                try:
                    with open(self.data_file, "w", encoding="utf-8") as f:
                        json.dump(self.submissions, f, indent=2, ensure_ascii=False)
                except Exception:
                    pass

            self.purged_ranges.append({
                "start": start_date_str,
                "end": end_date_str,
                "purged_at": purged_at,
            })
            self._save_purged_ranges()
            self._dirty = True
            self._cutoffs_cache_key = None
            self.save()
            return purged_count

    def clear_all(self):
        """Completely wipes all records from the tool's database (submissions and purged ranges)."""
        with self.lock:
            self.submissions = []
            self.sub_keys = set()
            self.task_history = {}
            self.submissions_by_version = {}
            self.purged_ranges = []
            self._save_purged_ranges()
            self._dirty = True
            self._cutoffs_cache_key = None
            self.save()

    def get_all_submissions(self, excluded_ranges=None, reset_checkpoint=None):
        """Returns all submissions with optional exclusion filter (O(1) fast path when unfiltered)."""
        with self.lock:
            if not excluded_ranges and not reset_checkpoint:
                return list(self.submissions)
            excluded_ranges = excluded_ranges or []
            res = []
            rc_cmp = (
                (reset_checkpoint if "." in reset_checkpoint else f"{reset_checkpoint}.000000")
                if reset_checkpoint
                else None
            )
            for s in self.submissions:
                ts = s.get("timestamp", "")
                if rc_cmp:
                    ts_cmp = ts if "." in ts else (f"{ts}.000000" if ts else "")
                    if ts_cmp and ts_cmp <= rc_cmp:
                        continue
                if excluded_ranges:
                    ph_d = s.get("ph_working_day", "")
                    sub_d = ts[:10]
                    skip = False
                    for r in excluded_ranges:
                        s_d = r.get("start", "")
                        e_d = r.get("end", "")
                        cleaned_at = r.get("cleaned_at", "")
                        if s_d and e_d:
                            if (s_d <= ph_d <= e_d) or (s_d <= sub_d <= e_d):
                                if cleaned_at and ts > cleaned_at:
                                    continue
                                skip = True
                                break
                    if skip:
                        continue
                res.append(s)
            return res

    def get_all_cutoffs(self):
        """Discovers all distinct cut-off IDs and metadata present in the database (cached)."""
        cur_ph = get_current_ph_working_day()
        with self.lock:
            cache_key = (len(self.submissions), cur_ph)
            if self._cutoffs_cache_key == cache_key and self._cutoffs_cache is not None:
                return self._cutoffs_cache
            cutoffs = {}
            for s in self.submissions:
                cid = s.get("cutoff_id")
                if cid and cid not in cutoffs:
                    cutoffs[cid] = {
                        "id": cid,
                        "label": s.get("cutoff_label", cid),
                        "start_date": cid[:7] + ("-01" if "-C1" in cid else "-16"),
                    }

            cur_cid, cur_s, cur_e, cur_lbl = get_cutoff_metadata(cur_ph)
            if cur_cid not in cutoffs:
                cutoffs[cur_cid] = {
                    "id": cur_cid,
                    "label": cur_lbl,
                    "start_date": cur_s,
                }

            result = sorted(list(cutoffs.values()), key=lambda x: x["id"], reverse=True)
            self._cutoffs_cache_key = cache_key
            self._cutoffs_cache = result
            return result


class ShiftSessionDatabase:
    """
    Permanently tracks daily shift hours and physical active time.
    Indexed by Philippine working day date (YYYY-MM-DD).
    """

    def __init__(self, data_file=SHIFT_SESSIONS_FILE):
        self.data_file = data_file
        self.lock = threading.RLock()
        self.sessions = {}
        self._dirty = False
        self.os_dir = os.path.dirname(os.path.abspath(data_file))
        os.makedirs(self.os_dir, exist_ok=True)
        self.load()

    def load(self):
        with self.lock:
            if not os.path.exists(self.data_file):
                self.sessions = {}
                return
            try:
                with open(self.data_file, "r", encoding="utf-8") as f:
                    self.sessions = json.load(f)
            except Exception:
                self.sessions = {}

    def save(self, force=False):
        """Thread-safe atomic save with dirty guard and retry for Windows file locks."""
        with self.lock:
            if not force and not self._dirty:
                return
            tmp_file = f"{self.data_file}.tmp"
            try:
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(self.sessions, f, indent=2, ensure_ascii=False)

                saved = False
                for attempt in range(5):
                    try:
                        if os.path.exists(self.data_file):
                            os.replace(tmp_file, self.data_file)
                        else:
                            os.rename(tmp_file, self.data_file)
                        saved = True
                        self._dirty = False
                        break
                    except PermissionError:
                        time.sleep(0.04 * (2 ** attempt))
                    except Exception:
                        break

                if not saved and os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass
            except Exception:
                if os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass

    def accumulate_time(self, ph_date, active_dt=0.0, shift_dt=0.0, uid=None):
        """Adds elapsed seconds to the specified working day."""
        with self.lock:
            if ph_date not in self.sessions:
                self.sessions[ph_date] = {
                    "shift_seconds": 0.0,
                    "active_seconds": 0.0,
                    "users": {},
                }
            entry = self.sessions[ph_date]
            entry["shift_seconds"] += shift_dt
            entry["active_seconds"] += active_dt
            if shift_dt > 0.0 or active_dt > 0.0:
                self._dirty = True
            if uid and active_dt > 0.0:
                if "users" not in entry:
                    entry["users"] = {}
                entry["users"][uid] = entry["users"].get(uid, 0.0) + active_dt

    def get_day_metrics(self, ph_date):
        with self.lock:
            return self.sessions.get(
                ph_date,
                {"shift_seconds": 0.0, "active_seconds": 0.0, "users": {}},
            )

    def get_cutoff_totals(self, cutoff_id):
        """Sums shift and physical active seconds across all days in a cutoff."""
        with self.lock:
            tot_shift = 0.0
            tot_active = 0.0
            day_map = {}
            for d_str, dat in self.sessions.items():
                cid, _, _, _ = get_cutoff_metadata(d_str)
                if cid == cutoff_id:
                    tot_shift += dat.get("shift_seconds", 0.0)
                    tot_active += dat.get("active_seconds", 0.0)
                    day_map[d_str] = dat
            return {
                "total_shift_seconds": tot_shift,
                "total_active_seconds": tot_active,
                "days": day_map,
            }

    def purge_date_range(self, start_date_str, end_date_str):
        """Permanently deletes daily shift and active time records within the date range."""
        with self.lock:
            to_del = [d for d in list(self.sessions.keys()) if start_date_str <= d <= end_date_str]
            for d in to_del:
                del self.sessions[d]
            if to_del:
                self._dirty = True
                self.save()
            return len(to_del)

    def clear_all(self):
        """Completely wipes all shift and active time session records from this tool's database."""
        with self.lock:
            self.sessions = {}
            self._dirty = True
            self.save()
