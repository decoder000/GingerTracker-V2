"""
Ginger Tracker Cut-off & Analytical KPI Engine

Aggregates telemetry according to Philippine Standard Time (PHT, UTC+8) working days
(10:00 PM to 09:59 PM BST = 1 working day), computes 6-card primary KPIs, project
performance with feature counts, role benchmarks (Checker, Labeler, Filterer, etc.),
per-day timelines, and exports audit-grade CSV.
"""

import os
import csv
from datetime import date, timedelta

from telemetry_store import (
    MasterTelemetryDatabase,
    ShiftSessionDatabase,
    get_cutoff_metadata,
    get_bd_interval_for_ph_date,
    get_current_ph_working_day,
    normalize_role,
    PROJECT_ROOT,
)


def format_hms(sec):
    sec = max(0, int(sec))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


class CutoffAnalyticsEngine:
    def __init__(self, master_db=None, shift_db=None):
        self.master_db = master_db or MasterTelemetryDatabase()
        self.shift_db = shift_db or ShiftSessionDatabase()
        self._report_cache = {}  # cache_key -> report dict

    def _get_file_mtime_ns(self, path):
        try:
            return os.stat(path).st_mtime_ns
        except Exception:
            return 0

    def _build_cache_key(self, cutoff_id, excluded_ranges, reset_checkpoint):
        sub_count = len(self.master_db.submissions)
        sub_mtime = self._get_file_mtime_ns(self.master_db.data_file)
        shift_mtime = self._get_file_mtime_ns(self.shift_db.data_file)
        shift_totals = self.shift_db.get_cutoff_totals(cutoff_id)
        shift_sig = (
            int(shift_totals["total_shift_seconds"]),
            int(shift_totals["total_active_seconds"]),
        )
        excl_key = (
            tuple((r.get("start", ""), r.get("end", ""), r.get("cleaned_at", "")) for r in excluded_ranges)
            if excluded_ranges
            else ()
        )
        return (cutoff_id, excl_key, reset_checkpoint, sub_count, sub_mtime, shift_mtime, shift_sig)

    def get_available_cutoffs(self):
        """Returns sorted list of available cutoffs."""
        return self.master_db.get_all_cutoffs()

    def get_cutoff_report(self, cutoff_id=None, excluded_ranges=None, reset_checkpoint=None):
        """
        Produces a complete analytical report for the specified cutoff_id.
        If cutoff_id is None, defaults to the current active cutoff.
        """
        if not cutoff_id:
            cur_ph = get_current_ph_working_day()
            cutoff_id, _, _, _ = get_cutoff_metadata(cur_ph)

        cache_key = self._build_cache_key(cutoff_id, excluded_ranges, reset_checkpoint)
        cached = self._report_cache.get(cache_key)
        if cached is not None:
            return cached

        all_subs = self.master_db.get_all_submissions(
            excluded_ranges=excluded_ranges,
            reset_checkpoint=reset_checkpoint,
        )
        cutoff_subs = [s for s in all_subs if s.get("cutoff_id") == cutoff_id]

        cutoff_subs_sorted = sorted(cutoff_subs, key=lambda x: x.get("timestamp", ""))

        start_d = cutoff_id[:7] + ("-01" if "-C1" in cutoff_id else "-16")
        _, _, end_d, cutoff_lbl = get_cutoff_metadata(start_d)

        total_submissions = len(cutoff_subs_sorted)
        task_id_set = set(s.get("task_id") for s in cutoff_subs_sorted if s.get("task_id"))
        unique_tasks = len(task_id_set)
        pushback_subs = [s for s in cutoff_subs_sorted if s.get("is_pushback", False)]
        pushback_count = len(pushback_subs)
        pushback_rate = (pushback_count / total_submissions) * 100.0 if total_submissions > 0 else 0.0

        ginger_worktime_sec = sum(s.get("worktime_seconds", 0) for s in cutoff_subs_sorted)

        shift_totals = self.shift_db.get_cutoff_totals(cutoff_id)
        shift_seconds = shift_totals["total_shift_seconds"]
        active_working_seconds = shift_totals["total_active_seconds"]

        util_phys_pct = (active_working_seconds / shift_seconds) * 100.0 if shift_seconds > 0 else 0.0
        util_ginger_pct = (ginger_worktime_sec / shift_seconds) * 100.0 if shift_seconds > 0 else 0.0
        util_ratio_pct = (ginger_worktime_sec / active_working_seconds) * 100.0 if active_working_seconds > 0 else 0.0

        avg_speed_min = (ginger_worktime_sec / 60.0) / total_submissions if total_submissions > 0 else 0.0

        feat_tot = sum(s.get("features_total", 0) for s in cutoff_subs_sorted)
        feat_add = sum(s.get("features_added", 0) for s in cutoff_subs_sorted)
        feat_del = sum(s.get("features_deleted", 0) for s in cutoff_subs_sorted)
        feat_mod = sum(s.get("features_modified", 0) for s in cutoff_subs_sorted)

        new_cnt = sum(
            1
            for s in cutoff_subs_sorted
            if s.get("task_category") == "New"
            or (not s.get("task_category") and not s.get("is_pushback"))
        )
        push_cnt = sum(
            1
            for s in cutoff_subs_sorted
            if s.get("task_category") == "Pushback"
            or (not s.get("task_category") and s.get("is_pushback"))
        )
        rev_cnt = sum(
            1
            for s in cutoff_subs_sorted
            if s.get("task_category") == "Reviewed" or s.get("is_reviewed")
        )
        rep_cnt = sum(
            1
            for s in cutoff_subs_sorted
            if s.get("task_category") == "Reported" or s.get("is_reported")
        )

        primary_kpis = {
            "total_submissions": total_submissions,
            "unique_tasks": unique_tasks,
            "pushback_count": pushback_count,
            "pushback_rate_pct": pushback_rate,
            "new_count": new_cnt,
            "reviewed_count": rev_cnt,
            "reported_count": rep_cnt,
            "active_working_seconds": active_working_seconds,
            "active_working_hms": format_hms(active_working_seconds),
            "ginger_worktime_seconds": ginger_worktime_sec,
            "ginger_worktime_hms": format_hms(ginger_worktime_sec),
            "shift_seconds": shift_seconds,
            "shift_hms": format_hms(shift_seconds),
            "utilization_physical_pct": util_phys_pct,
            "utilization_ginger_pct": util_ginger_pct,
            "utilization_ratio_pct": util_ratio_pct,
            "avg_speed_minutes": avg_speed_min,
            "features_total": feat_tot,
            "features_added": feat_add,
            "features_deleted": feat_del,
            "features_modified": feat_mod,
        }

        prj_groups = {}
        for s in cutoff_subs_sorted:
            pid = str(s.get("project_id") or "Unknown")
            cat = s.get("task_category") or ("Pushback" if s.get("is_pushback") else "New")
            if pid not in prj_groups:
                prj_groups[pid] = {
                    "project_id": pid,
                    "maps_submitted": 0,
                    "new_maps": 0,
                    "pushback_maps": 0,
                    "reviewed_maps": 0,
                    "reported_maps": 0,
                    "ginger_worktime_sec": 0,
                    "features_total": 0,
                    "features_added": 0,
                    "features_deleted": 0,
                    "features_modified": 0,
                }
            grp = prj_groups[pid]
            grp["maps_submitted"] += 1
            if cat == "New":
                grp["new_maps"] += 1
            elif cat == "Pushback":
                grp["pushback_maps"] += 1
            elif cat == "Reviewed":
                grp["reviewed_maps"] += 1
            elif cat == "Reported":
                grp["reported_maps"] += 1
            else:
                grp["new_maps"] += 1

            grp["ginger_worktime_sec"] += s.get("worktime_seconds", 0)
            grp["features_total"] += s.get("features_total", 0)
            grp["features_added"] += s.get("features_added", 0)
            grp["features_deleted"] += s.get("features_deleted", 0)
            grp["features_modified"] += s.get("features_modified", 0)

        project_performance = []
        for pid, grp in prj_groups.items():
            cnt = grp["maps_submitted"]
            share_pct = (cnt / total_submissions) * 100.0 if total_submissions > 0 else 0.0
            avg_p_speed = (grp["ginger_worktime_sec"] / 60.0) / cnt if cnt > 0 else 0.0
            project_performance.append(
                {
                    "project_id": pid,
                    "maps_submitted": cnt,
                    "new_maps": grp["new_maps"],
                    "pushback_maps": grp["pushback_maps"],
                    "reviewed_maps": grp["reviewed_maps"],
                    "reported_maps": grp["reported_maps"],
                    "share_pct": share_pct,
                    "ginger_worktime_sec": grp["ginger_worktime_sec"],
                    "ginger_worktime_hms": format_hms(grp["ginger_worktime_sec"]),
                    "avg_speed_min": avg_p_speed,
                    "features_total": grp["features_total"],
                    "features_added": grp["features_added"],
                    "features_deleted": grp["features_deleted"],
                    "features_modified": grp["features_modified"],
                }
            )

        project_performance.sort(key=lambda x: x["maps_submitted"], reverse=True)

        role_groups = {}
        for s in cutoff_subs_sorted:
            r = normalize_role(s.get("role") or "Checker")
            if r not in role_groups:
                role_groups[r] = []
            role_groups[r].append(s)

        STANDARD_ROLES_ORDER = ["Checker", "Labeler", "Filterer", "Reviewer", "Judger"]
        discovered_roles = []
        for r in STANDARD_ROLES_ORDER:
            if r in role_groups:
                discovered_roles.append(r)
        for r in sorted(role_groups.keys()):
            if r not in discovered_roles:
                discovered_roles.append(r)

        if not discovered_roles:
            discovered_roles = ["Checker", "Labeler"]

        role_kpis = {}
        for r_name in discovered_roles:
            subs = role_groups.get(r_name, [])
            cnt = len(subs)
            r_tasks = set(s.get("task_id") for s in subs if s.get("task_id"))
            r_push = sum(1 for s in subs if s.get("is_pushback", False))
            r_work = sum(s.get("worktime_seconds", 0) for s in subs)
            r_avg_min = (r_work / 60.0) / cnt if cnt > 0 else 0.0
            r_push_rate = (r_push / cnt) * 100.0 if cnt > 0 else 0.0

            role_kpis[r_name] = {
                "role": r_name,
                "maps_submitted": cnt,
                "unique_tasks": len(r_tasks),
                "pushback_count": r_push,
                "pushback_rate_pct": r_push_rate,
                "ginger_worktime_sec": r_work,
                "ginger_worktime_hms": format_hms(r_work),
                "avg_speed_min": r_avg_min,
            }

        day_sub_map = {}
        for s in cutoff_subs_sorted:
            d_str = s.get("ph_working_day", "")
            if not d_str:
                continue
            if d_str not in day_sub_map:
                day_sub_map[d_str] = []
            day_sub_map[d_str].append(s)

        try:
            p_start = [int(x) for x in start_d.split("-")]
            p_end = [int(x) for x in end_d.split("-")]
            dt_cur = date(p_start[0], p_start[1], p_start[2])
            dt_max = date(p_end[0], p_end[1], p_end[2])
        except Exception:
            dt_cur = date.today()
            dt_max = date.today()

        per_day_timeline = []
        cur_ph_today = get_current_ph_working_day()

        while dt_cur <= dt_max:
            d_str = dt_cur.strftime("%Y-%m-%d")

            if (
                d_str > cur_ph_today
                and d_str not in day_sub_map
                and d_str not in shift_totals["days"]
            ):
                dt_cur += timedelta(days=1)
                continue

            d_subs = day_sub_map.get(d_str, [])
            d_maps = len(d_subs)
            d_unique = len(set(s.get("task_id") for s in d_subs if s.get("task_id")))
            d_push = sum(1 for s in d_subs if s.get("is_pushback", False))
            d_ginger_sec = sum(s.get("worktime_seconds", 0) for s in d_subs)

            d_shift_dat = shift_totals["days"].get(
                d_str, self.shift_db.get_day_metrics(d_str)
            )
            d_shift_sec = d_shift_dat.get("shift_seconds", 0.0)
            d_active_sec = d_shift_dat.get("active_seconds", 0.0)

            d_util = (d_active_sec / d_shift_sec) * 100.0 if d_shift_sec > 0 else 0.0
            d_avg_spd = (d_ginger_sec / 60.0) / d_maps if d_maps > 0 else 0.0

            per_day_timeline.append(
                {
                    "ph_date": d_str,
                    "bd_window": get_bd_interval_for_ph_date(d_str),
                    "maps_submitted": d_maps,
                    "unique_tasks": d_unique,
                    "pushback_count": d_push,
                    "active_working_sec": d_active_sec,
                    "active_working_hms": format_hms(d_active_sec),
                    "ginger_worktime_sec": d_ginger_sec,
                    "ginger_worktime_hms": format_hms(d_ginger_sec),
                    "shift_sec": d_shift_sec,
                    "shift_hms": format_hms(d_shift_sec),
                    "utilization_pct": d_util,
                    "avg_speed_min": d_avg_spd,
                }
            )

            dt_cur += timedelta(days=1)

        per_day_timeline.sort(key=lambda x: x["ph_date"], reverse=True)

        ledger = sorted(
            cutoff_subs_sorted, key=lambda x: x.get("timestamp", ""), reverse=True
        )

        report = {
            "cutoff_info": {
                "id": cutoff_id,
                "label": cutoff_lbl,
                "start_date": start_d,
                "end_date": end_d,
                "working_day_cycle": "10:00 PM – 09:59 PM BST (Philippine Standard)",
            },
            "primary_kpis": primary_kpis,
            "project_performance": project_performance,
            "role_kpis": role_kpis,
            "discovered_roles": discovered_roles,
            "per_day_timeline": per_day_timeline,
            "submissions_ledger": ledger,
        }
        if len(self._report_cache) > 16:
            self._report_cache.clear()
        self._report_cache[cache_key] = report
        return report

    def export_cutoff_csv(self, cutoff_id, output_path=None):
        """
        Exports all submissions for the specified cutoff to an audit-ready CSV.
        """
        rep = self.get_cutoff_report(cutoff_id)
        ledger = rep["submissions_ledger"]
        lbl_clean = (
            rep["cutoff_info"]["label"]
            .replace(" ", "_")
            .replace("(", "")
            .replace(")", "")
            .replace("-", "_")
        )

        if not output_path:
            out_dir = PROJECT_ROOT
            output_path = os.path.join(
                out_dir, f"GingerTracker_Cutoff_Audit_{cutoff_id}_{lbl_clean}.csv"
            )

        headers = [
            "Timestamp_BST",
            "End_Timestamp_BST",
            "Working_Day_PHT",
            "Cutoff_ID",
            "User_Account",
            "Role",
            "Project_ID",
            "Task_Name",
            "Task_ID",
            "Task_Category",
            "QC_Evaluator",
            "Reviewer_Name",
            "Former_Checker",
            "Judger_Name",
            "Submission_Badge",
            "Submission_Iteration",
            "Is_Pushback",
            "Shp_Version",
            "Ginger_Worktime_Seconds",
            "Ginger_Worktime_Formatted",
            "Features_Total",
            "Features_Added",
            "Features_Deleted",
            "Features_Modified",
            "Comments_Added",
            "Comments_Deleted",
            "HTTP_Code",
            "Curl_Code",
            "Verified",
        ]

        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            for s in ledger:
                writer.writerow(
                    [
                        s.get("timestamp", ""),
                        s.get("end_timestamp", ""),
                        s.get("ph_working_day", ""),
                        s.get("cutoff_id", ""),
                        s.get("user_id", ""),
                        normalize_role(s.get("role", "Checker")),
                        s.get("project_id", ""),
                        s.get("task_name", ""),
                        s.get("task_id", ""),
                        s.get("task_category", "New"),
                        s.get("qc_evaluator", "-"),
                        s.get("reviewer_name", ""),
                        s.get("former_checker_name", ""),
                        s.get("judger_name", ""),
                        s.get("pushback_badge", "New Map"),
                        s.get("submission_iteration", 1),
                        s.get("is_pushback", False),
                        s.get("shp_version", ""),
                        s.get("worktime_seconds", 0),
                        format_hms(s.get("worktime_seconds", 0)),
                        s.get("features_total", 0),
                        s.get("features_added", 0),
                        s.get("features_deleted", 0),
                        s.get("features_modified", 0),
                        s.get("comments_added", 0),
                        s.get("comments_deleted", 0),
                        s.get("http_code", "200"),
                        s.get("curl_code", "0"),
                        s.get("is_verified", True),
                    ]
                )

        return output_path
