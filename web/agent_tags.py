"""Read the current local annotations and aggregate by repository, never by row."""
import json
import re
from collections import Counter, defaultdict
import app_store


def read_tags(data):
    try:
        store = (app_store.state("tags", {})[0] if app_store.enabled() else
                 json.loads((data.parent / "tags/projects.json").read_bytes()))
        assignments = store["assignments"]
        if not isinstance(assignments, dict):
            return [], {}
        catalog = [s for s in store.get("tags", []) if isinstance(s, str) and s]
        return catalog, assignments
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [], {}


def tag_request(query, catalog, prior):
    # Suppress submatches such as “数据” within “数据库” and words in repository slugs.
    labels = sorted([*catalog, "未标注"], key=len, reverse=True)

    def match(text):
        text = re.sub(r"[\w.-]+/[\w.-]+", "", text.lower(), flags=re.ASCII)
        found = []
        for label in labels:
            name = label.lower()
            if name in text and ((name == "未标注" and "分布" not in text) or
                                 (name != "未标注" and "标签" in text) or f"「{name}」" in text or
                                 re.search(re.escape(name) + r"(?:类|相关|领域|方向|项目|仓库|板块|方面|有哪些|的项目|呢)", text)):
                found.append(label)
                text = text.replace(name, " ")
        return found

    selected = match(query)
    if not selected and re.search("该标签|这个标签|这些标签|其中|这些项目|它们|继续|呢", query):
        previous = next((x["content"] for x in reversed(prior) if x.get("role") == "user"), "")
        selected = match(previous)
    return selected, bool(selected or re.search("标签|未标注|置信度|分类依据", query))


def add_tag_context(add, saved, selected, query, snaps, dates, periods, names, page, named):
    page_only = page and not re.search("全库|全部归档|所有项目|全榜|所有标签", query)
    subset = {repo.lower() for repo in page["repos"]} if page_only else None
    if named and not page_only and not selected:
        subset = set(named)
    seen = defaultdict(set)
    latest = {}
    for p in periods:
        count = 0
        for day in dates:
            for row in snaps[day]["lists"][p]:
                key = row["repo"].lower()
                if subset is not None and key not in subset:
                    continue
                count += 1
                seen[key].add(day)
                if key not in latest or latest[key][0] < day:
                    latest[key] = (day, row)
        add("标签统计使用的上榜记录条数：", count,
            source=(dates[-1], p, dates[0] if len(dates) > 1 else None))

    counts = Counter()
    matches = []
    intersection = len(selected) > 1 and bool(re.search("同时|交集|都带|兼具", query))
    for key, days in seen.items():
        entry = saved.get(key, {})
        labels = entry.get("tags") or ["未标注"]
        counts.update(labels)
        if selected and not (all if intersection else any)(t in labels for t in selected):
            continue
        day, row = latest[key]
        matches.append([row["repo"], labels, len(days), str(day), row.get("stars_total"),
                        entry.get("confidence"), "手动" if entry.get("manual") else
                        "Codex" if key in saved else "待识别"])
    key_index = 3
    if re.search("天数最多|上榜最多|最常|最频繁|按上榜天数", query):
        key_index = 2
    elif re.search("累计|总星|star.*最多", query):
        key_index = 4
    matches.sort(key=lambda r: (r[key_index] or 0, r[4] or 0), reverse=True)
    meta = {"范围": "本页" if page_only else "指定仓库" if subset is not None else "归档",
            "起": str(dates[0]), "止": str(dates[-1]), "榜单": [names[p] for p in periods],
            "去重项目": len(seen), "待识别": sum(k not in saved for k in seen),
            "未标注": counts["未标注"],
            "项目数按标签降序": {k: n for k, n in counts.most_common() if k != "未标注"}, "筛选": selected,
            "匹配方式": "交集" if intersection else "任一", "匹配项目数": len(matches)}
    add("本机当前标签统计（非 GitHub Topics，同一项目可有多个标签，未标注包含待识别，同日跨榜只算一天）：", meta)
    if not selected and "代表" in query:
        ranked = sorted(matches, key=lambda r: r[4] or 0, reverse=True)
        add("项目数前十标签的代表项目（按末次累计 Star 取前二）：",
            {tag: [r[0] for r in ranked if tag in r[1]][:2]
             for tag in list(meta["项目数按标签降序"])[:10]})
    if selected or subset is not None or re.search("哪些项目|置信度|分类依据", query):
        label = "匹配项目按" + {2: "上榜天数", 3: "最后上榜", 4: "累计 Star"}[key_index]
        add(label + "降序，仅列前 40 个 [仓库,标签,上榜天数,最后上榜日,末次累计 Star,置信度%,标注方式]：",
            matches[:40])
        if re.search("原因|理由|为什么|依据|来源|置信度|简介|介绍", query):
            for row in matches[:10]:
                entry = saved.get(row[0].lower(), {})
                add("标签资料 [仓库,中文简介,识别依据,来源类型]：",
                    [row[0], entry.get("brief"), entry.get("reason"),
                     [s.get("label") for s in entry.get("sources", [])]])
    return f"核对{meta['范围']}内 {len(seen)} 个项目的本机标签，匹配 {len(matches)} 个，待识别 {meta['待识别']} 个。"
