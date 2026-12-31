"""Build the web client against a validated REST schema and the fixed SQLite service."""

import hashlib
import json
import re

import diy_agent as agent
import diy_api_runtime as api
import diy_bundle
import diy_fullstack

# Only the network-disabled srcdoc preview and file:// copy use temporary records.
_CLIENT = r"""
window.diy = (() => {
  const preview = !/^https?:$/.test(location.protocol);
  const tables = new Map(SCHEMA.resources.map(r => [r.name,
    r.rows.map((row,i) => ({...row,id:i+1}))]));
  const next = new Map([...tables].map(([key,rows]) => [key,rows.length+1]));
  async function request(name, method, data, id) {
    if (!tables.has(name) && name!=='checkout') throw Error('未知资源');
    if (id!==undefined && !Number.isSafeInteger(id)) throw Error('编号无效');
    if (preview) {
      const rows = tables.get(name);
      if (method==='GET') return rows.map(row=>({...row}));
      if (name==='checkout') {
        const cart=tables.get('cart'), purchased=new Set(), products=new Set();
        const lines=data.items.map(line => {
          if (products.has(line.product_id) || !Number.isSafeInteger(line.quantity) || line.quantity<1)
            throw Error('请核对商品和数量');
          products.add(line.product_id);
          if (line.cart_id!==undefined) {
            const row=cart?.find(r=>r.id===line.cart_id);
            if (!row || row.product_id!==line.product_id || row.quantity!==line.quantity)
              throw Error('购物车已变化，请刷新');
            purchased.add(row.id);
          }
          const p=tables.get('products').find(p=>p.id===line.product_id);
          if (!p || p.stock<line.quantity) throw Error('库存不足');
          return {product_id:p.id,quantity:line.quantity,price:p.price};
        });
        if (purchased.size) tables.set('cart',cart.filter(r=>!purchased.has(r.id)));
        lines.forEach(l=>tables.get('products').find(p=>p.id===l.product_id).stock-=l.quantity);
        return request('orders','POST',{items:JSON.stringify(lines),status:'pending',
          total:lines.reduce((s,l)=>s+l.quantity*l.price,0)});
      }
      if (method==='POST') {
        const row={...data,id:next.get(name)};
        next.set(name,row.id+1); rows.push(row); return {...row};
      }
      const i=rows.findIndex(r=>r.id===id);
      if (i<0) throw Error('记录不存在');
      if (method==='DELETE') return rows.splice(i,1)[0];
      return {...Object.assign(rows[i],data)};
    }
    const path='/api/'+name+(id===undefined?'':'/'+id);
    let result=[], offset=0;
    for (;;) {
      const res=await fetch(path+(method==='GET'?'?limit=100&offset='+offset:''),{
        method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
      });
      const value=await res.json();
      if (!res.ok) throw Error(res.status===409?'库存不足或记录冲突':value.error||'请求失败');
      if (method!=='GET') return value;
      result=result.concat(value.items); offset=result.length;
      if (!value.items.length || offset>=value.total) return result;
    }
  }
  return Object.freeze({preview,list:name=>request(name,'GET'),create:(name,data)=>request(name,'POST',data),
    patch:(name,id,data)=>request(name,'PATCH',data,id),remove:(name,id)=>request(name,'DELETE',undefined,id),
    checkout:items=>request('checkout','POST',{items})});
})();
"""


def _schema(p, stop, context):
    previous = p.get("apiSpec")
    task = """为前后端一体应用设计 SQLite REST 资源。输出 {"spec":资源对象}，与 example 同格式，保持原有字段并满足最新需求。
1~8 个资源，每个 1~16 个字段，资源和字段名用小写字母开头的 snake_case，不能使用 id、limit、offset、checkout。
类型只用 string、number、integer、boolean。每个资源有 rows 数组，id 由服务从 1 开始分配。只用虚构数据，不存口令。
商品商城必须使用 products(name:string,price:number,stock:integer) 可附加类别、规格、上下架等字段，价格以元计，给出多条商品数据。
商城同时必须有 orders(items:string,total:number,status:string)，无其他必填字段，初始为空；cart(product_id:integer,quantity:integer) 初始为空。
无需用户认证、支付或真实个人信息。"""
    for attempt in range(2):
        out = agent.ask(
            p, stop, task, dict(context, previousSpec=previous, example=api.sample())
        )
        try:
            spec = api.clean_spec(out["spec"])
            if any(r["name"] == "checkout" for r in spec["resources"]):
                raise ValueError()
            if re.search("商城|电商|购物车", p["brief"]) and not _shop(spec):
                raise ValueError()
            return spec
        except (KeyError, ValueError, TypeError):
            task += "上一次资源类型或字段不合法，严格遵照要求重写。"
    raise ValueError("前后端资源定义无效，请重试。")


def _shop(spec):
    return diy_fullstack._shop({r["name"]: r for r in spec["resources"]})


def package(p, spec, prototype, libraries, plan):
    spec = api.clean_spec(spec)
    js = prototype.get("js", "")
    aliases = ["diy", *re.findall(r"\b([a-zA-Z_]\w*)\s*=\s*window\.diy\b(?!\s*\.)", js)]

    def uses(method):
        return re.search(
            r"\b(?:" + "|".join(aliases) + r")\s*\.\s*" + method + r"\s*\(", js
        )

    if not uses("list") or re.search(r"\b(?:fetch|XMLHttpRequest|WebSocket)\s*\(", js):
        raise ValueError("请使用 diy.list 加载数据，禁止绕过同源接口。")
    if _shop(spec) and not uses("checkout"):
        raise ValueError("商城必须调用 diy.checkout 完成下单与扣库存。")
    if (
        _shop(spec)
        and any(r["name"] == "cart" for r in spec["resources"])
        and not re.search(r"\bcart_id\b", js)
    ):
        raise ValueError("结算时请使用 cart_id 指定购物车记录编号。")
    client = _CLIENT.replace("SCHEMA", json.dumps(spec, ensure_ascii=False))
    html, notices, files = agent.pack(p["title"], prototype, libraries, client=client)
    site = api._json({"html": html.decode(), "spec": spec})
    diy_fullstack.clean_site(site)
    runtime = {
        "path": "server.py",
        "content": diy_fullstack.SERVER + diy_fullstack.LOCAL_RUNNER,
    }
    specfile = {
        "path": "spec.json",
        "content": json.dumps(spec, ensure_ascii=False, indent=2),
    }
    # Keep previously supplied integration examples separate from the fixed running server.
    extras = [f for f in p.get("baseFiles", []) if f["path"].startswith("server/")]
    src = diy_bundle.clean_files([*files, runtime, specfile, *extras])
    if len(src) != len(files) + 2 + len(extras):
        raise ValueError("工程文件超出限制，请简化后重试。")
    p.update(
        status="built",
        stack=[
            "HTML",
            "CSS",
            "JavaScript",
            *[lib["name"] for lib in libraries],
            "Python",
            "SQLite",
        ],
        apiSpec=spec,
        selected=agent.selected(p, p["choices"]),
        digest=hashlib.sha256(site).hexdigest(),
        files=src,
        notices=notices,
        plan={
            "overview": agent._text(plan.get("overview"), 1500),
            "architecture": "同源前端、Python REST API 和 SQLite。工作台离线预览使用示例数据。",
            "steps": agent._strings(plan.get("steps")),
            "tests": agent._strings(plan.get("tests")),
            "risks": [
                "仅供内网演示。没有用户隔离，不接入真实支付。",
                *agent._strings(plan.get("risks")),
            ],
            "interfaces": ["/api/" + r["name"] for r in spec["resources"]]
            + (["POST /api/checkout"] if _shop(spec) else []),
        },
    )
    p.pop("baseFiles", None)
    p.pop("basePlan", None)
    return site


def build(p, stop, progress, context, libraries):
    progress("Codex · 设计前后端数据模型和接口")
    spec = _schema(p, stop, context)
    context.update(
        spec=spec,
        checkout=_shop(spec),
        baseFiles=[f for f in p.get("baseFiles", []) if f["path"].startswith("app/")],
    )
    instruction = """实现前后端一体网页。返回 {"prototype":{"html":"body 片段","css":"完整样式","js":"完整原生JS"},"plan":{"overview":"概述","steps":[],"tests":[],"risks":[]}}。
根据 changes 最后的改动、选件和 baseFiles 实现完整应用，沿用原功能和设计，必须实际调用 requiredGlobals 中的每个预置库。
强制静态检查：js 必须原样出现 window.diy.list(，若为商城还必须原样出现 window.diy.checkout(。直接调用，禁止解构、别名和自行封装网络访问，错误时页面上给出重试入口。
页面已有 window.diy，禁止自己定义，异步函数 await diy.list('资源名') 直接返回记录数组，id 为整数，await diy.create(name,data)、diy.patch(name,id,data)、diy.remove(name,id) 返回单个对象。所有业务数据用此接口加载和写入，刷新可读，字段名与 spec 完全一致。diy.preview 为 true 时标注离线示例。
若 checkout=true 必须使用 await window.diy.checkout([{product_id:数字,quantity:数字}]) 提交订单。有 cart 资源时必须使用服务端购物车，并在每一行附带 cart_id:row.id，后端原子移除这些购物车记录、扣库存并返回订单 {id,items:JSON字符串,total:元,status:'pending'}。items 解码为 [{product_id,quantity,price}]。成功后重新读取购物车、库存和订单，不要再次删除。处理失败，用户文案使用中文。
只用原生 JavaScript、事件监听和 textContent 构造数据，不拼接不可信 HTML。不得使用外链、网络请求、storage、inline 事件、alert、脚本或动态执行。响应式，页面精致，兼容明暗模式，避免重复提交，捕获异常并显示。"""
    for attempt in range(2):
        progress("Codex · 编写同源页面并对接 REST 接口")
        out = agent.ask(p, stop, instruction, context)
        try:
            if not isinstance(out.get("prototype"), dict) or not agent._text(
                out["prototype"].get("js")
            ):
                raise ValueError("缺少完整的 JS 代码")
            return package(
                p,
                spec,
                out["prototype"],
                libraries,
                out.get("plan") if isinstance(out.get("plan"), dict) else {},
            )
        except ValueError as exc:
            if attempt:
                raise
            context["correction"] = str(exc)[:200]
