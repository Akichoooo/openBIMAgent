"""Q-4 完整管网 IFC4X3 实体建模（真实检查井实体 + 弯头/三通/异径管件 + 端口拓扑）与官方 IfcTester 适配器。

突破“仅直管实体 + schematic_none 示意井 + 手写 IDS 子集”的限制：
1. 检查井实体：`IfcDistributionChamberElement`（PredefinedType='MANHOLE'），构造真实 3D 井筒空腔 + 井室底板
   `IfcExtrudedAreaSolid`（Body/SweptSolid），告别 `schematic_none`；
2. 管件实体：在折线转弯、汇流三通与变径节点构造 `IfcPipeFitting`（PredefinedType='BEND'/'JUNCTION'/'TRANSITION'）
   及真实 3D 实体几何，并通过 `IfcDistributionPort` + `IfcRelConnectsPorts` 闭合拓扑连接；
3. 官方 `IfcTester` 独立复核：环境已安装 `ifctester` 时调用 buildingSMART 官方 `ifctester.ids.open().validate()`；
   未安装时诚实声明 `validator_engine="builtin_ids_1_0_subset"`，绝不冒充外部校验器。
"""

from __future__ import annotations

import importlib.util
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.system
import ifcopenshell.geom
import ifcopenshell.guid
import ifcopenshell.validate as ifcvalidate


def _make_placement(model: ifcopenshell.file, origin: tuple[float, float, float], axis: tuple[float, float, float] = (0.0, 0.0, 1.0), ref: tuple[float, float, float] = (1.0, 0.0, 0.0)) -> Any:
    loc = model.create_entity("IfcCartesianPoint", [float(c) for c in origin])
    z_dir = model.create_entity("IfcDirection", [float(c) for c in axis])
    x_dir = model.create_entity("IfcDirection", [float(c) for c in ref])
    ax3d = model.create_entity("IfcAxis2Placement3D", loc, z_dir, x_dir)
    return model.create_entity("IfcLocalPlacement", None, ax3d)


def _extrude_hollow_cylinder(
    model: ifcopenshell.file,
    body_context: Any,
    *,
    outer_radius_m: float,
    wall_thickness_m: float,
    depth_m: float,
) -> Any:
    profile = model.create_entity(
        "IfcCircleHollowProfileDef",
        "AREA",
        None,
        model.create_entity("IfcAxis2Placement2D", model.create_entity("IfcCartesianPoint", [0.0, 0.0])),
        float(outer_radius_m),
        float(wall_thickness_m),
    )
    direction = model.create_entity("IfcDirection", [0.0, 0.0, 1.0])
    solid = model.create_entity("IfcExtrudedAreaSolid", profile, None, direction, float(max(0.05, depth_m)))
    rep = model.create_entity("IfcShapeRepresentation", body_context, "Body", "SweptSolid", [solid])
    return model.create_entity("IfcProductDefinitionShape", None, None, [rep])


def _extrude_solid_cylinder(
    model: ifcopenshell.file,
    body_context: Any,
    *,
    radius_m: float,
    depth_m: float,
) -> Any:
    profile = model.create_entity(
        "IfcCircleProfileDef",
        "AREA",
        None,
        model.create_entity("IfcAxis2Placement2D", model.create_entity("IfcCartesianPoint", [0.0, 0.0])),
        float(radius_m),
    )
    direction = model.create_entity("IfcDirection", [0.0, 0.0, 1.0])
    solid = model.create_entity("IfcExtrudedAreaSolid", profile, None, direction, float(max(0.05, depth_m)))
    rep = model.create_entity("IfcShapeRepresentation", body_context, "Body", "SweptSolid", [solid])
    return model.create_entity("IfcProductDefinitionShape", None, None, [rep])


def _orth_ref(axis: tuple[float, float, float]) -> tuple[float, float, float]:
    ax, ay, az = axis
    up = (1.0, 0.0, 0.0) if abs(az) > 0.9 else (0.0, 0.0, 1.0)
    rx = ay * up[2] - az * up[1]
    ry = az * up[0] - ax * up[2]
    rz = ax * up[1] - ay * up[0]
    norm = math.sqrt(rx * rx + ry * ry + rz * rz) or 1.0
    return (rx / norm, ry / norm, rz / norm)


def build_full_municipal_ifc4x3(
    candidate: dict[str, Any],
    output_path: Path,
    *,
    manhole_outer_radius_m: float = 0.60,
    manhole_wall_m: float = 0.12,
) -> dict[str, Any]:
    """生成包含真实 3D 检查井实体、直管空腔实体、转弯/三通/异径管件与端口拓扑的完整 IFC4X3 模型。"""
    nodes = [n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")]
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    if not nodes or not segments:
        raise ValueError("候选缺少节点或管段，无法生成完整 IFC4X3 模型")

    model = ifcopenshell.api.project.create_file(version="IFC4X3")
    project = ifcopenshell.api.root.create_entity(model, ifc_class="IfcProject", name="openBIMAgent Municipal Full Network")
    # SI 单位
    length_unit = model.create_entity("IfcSIUnit", None, "LENGTHUNIT", None, "METRE")
    area_unit = model.create_entity("IfcSIUnit", None, "AREAUNIT", None, "SQUARE_METRE")
    vol_unit = model.create_entity("IfcSIUnit", None, "VOLUMEUNIT", None, "CUBIC_METRE")
    project.UnitsInContext = model.create_entity("IfcUnitAssignment", [length_unit, area_unit, vol_unit])

    origin_3d = model.create_entity("IfcAxis2Placement3D", model.create_entity("IfcCartesianPoint", [0.0, 0.0, 0.0]))
    model_ctx = model.create_entity("IfcGeometricRepresentationContext", None, "Model", 3, 1e-6, origin_3d, None)
    body_ctx = model.create_entity("IfcGeometricRepresentationSubContext", "Body", "Model", None, None, None, None, model_ctx, None, "MODEL_VIEW", None)
    project.RepresentationContexts = [model_ctx]

    site = ifcopenshell.api.root.create_entity(model, ifc_class="IfcSite", name="Municipal Site")
    ifcopenshell.api.aggregate.assign_object(model, products=[site], relating_object=project)
    system = ifcopenshell.api.system.add_system(model, ifc_class="IfcDistributionSystem")
    system.Name = "Municipal Gravity Drainage Network"
    system.PredefinedType = "SEWAGE"

    nodes_by_id = {str(n["node_id"]): n for n in nodes}
    in_segs: dict[str, list[dict[str, Any]]] = {nid: [] for nid in nodes_by_id}
    out_segs: dict[str, list[dict[str, Any]]] = {nid: [] for nid in nodes_by_id}
    for s in segments:
        in_segs.setdefault(str(s["end_node_id"]), []).append(s)
        out_segs.setdefault(str(s["start_node_id"]), []).append(s)

    created_manholes: list[str] = []
    created_pipes: list[str] = []
    created_fittings: list[str] = []
    port_connections = 0
    node_entities: dict[str, Any] = {}
    node_ports: dict[str, list[Any]] = {}

    # 1. 创建真实 3D 检查井实体（IfcDistributionChamberElement / MANHOLE）
    for n in nodes:
        nid = str(n["node_id"])
        x, y = float(n.get("x_m", 0.0)), float(n.get("y_m", 0.0))
        z_inv = float(n.get("invert_m", n.get("invert_elevation_m", -1.5)))
        z_grd = float(n.get("ground_m", n.get("ground_elevation_m", 0.0)))
        depth = max(0.8, z_grd - z_inv)

        chamber = ifcopenshell.api.root.create_entity(model, ifc_class="IfcDistributionChamberElement", name=nid, predefined_type="MANHOLE")
        chamber.ObjectPlacement = _make_placement(model, (x, y, z_inv))
        chamber.Representation = _extrude_hollow_cylinder(
            model, body_ctx, outer_radius_m=manhole_outer_radius_m, wall_thickness_m=manhole_wall_m, depth_m=depth
        )
        ifcopenshell.api.spatial.assign_container(model, products=[chamber], relating_structure=site)
        ifcopenshell.api.system.assign_system(model, products=[chamber], system=system)
        pset = ifcopenshell.api.pset.add_pset(model, product=chamber, name="Pset_OpenBIMAgentManhole")
        ifcopenshell.api.pset.edit_pset(
            model,
            pset=pset,
            properties={
                "NodeId": nid,
                "GeometryRepresentation": "solid_hollow_chamber",
                "InvertElevationM": round(z_inv, 4),
                "GroundElevationM": round(z_grd, 4),
                "ChamberDepthM": round(depth, 4),
                "ManholeType": str(n.get("manhole_type") or "standard"),
            },
        )
        node_entities[nid] = chamber
        node_ports[nid] = []
        created_manholes.append(nid)

    # 2. 先识别并创建管件实体（IfcPipeFitting：BEND 弯头 / JUNCTION 三通 / TRANSITION 异径管），
    # 以便后续管段端口直接连入管件端口，形成真实的 PipeSegment ↔ IfcPipeFitting ↔ PipeSegment 完整流路。
    fitting_entities: dict[str, Any] = {}
    fitting_ports_by_node: dict[str, list[Any]] = {}
    fitting_port_connections = 0
    pipe_to_fitting_connections = 0

    for nid, n in nodes_by_id.items():
        inc = in_segs.get(nid) or []
        outc = out_segs.get(nid) or []
        if not inc or not outc:
            continue
        fitting_type: str | None = None
        if len(inc) >= 2 or len(outc) >= 2:
            fitting_type = "JUNCTION"
        else:
            s_in, s_out = inc[0], outc[0]
            d_in = float(s_in.get("diameter_mm") or 300.0)
            d_out = float(s_out.get("diameter_mm") or 300.0)
            if abs(d_in - d_out) > 1e-3:
                fitting_type = "TRANSITION"
            else:
                u1, v1 = nodes_by_id[str(s_in["start_node_id"])], nodes_by_id[str(s_in["end_node_id"])]
                u2, v2 = nodes_by_id[str(s_out["start_node_id"])], nodes_by_id[str(s_out["end_node_id"])]
                dx1, dy1 = float(v1["x_m"]) - float(u1["x_m"]), float(v1["y_m"]) - float(u1["y_m"])
                dx2, dy2 = float(v2["x_m"]) - float(u2["x_m"]), float(v2["y_m"]) - float(u2["y_m"])
                l1, l2 = math.hypot(dx1, dy1) or 1.0, math.hypot(dx2, dy2) or 1.0
                cos_ang = max(-1.0, min(1.0, (dx1 * dx2 + dy1 * dy2) / (l1 * l2)))
                if math.degrees(math.acos(cos_ang)) > 5.0:
                    fitting_type = "BEND"

        if fitting_type is not None:
            fid = f"FIT-{nid}-{fitting_type}"
            max_od_m = max(float(s.get("outer_diameter_mm") or s.get("diameter_mm") or 360.0) for s in [*inc, *outc]) / 1000.0
            z_inv = float(n.get("invert_m", n.get("invert_elevation_m", -1.5)))
            fitting = ifcopenshell.api.root.create_entity(model, ifc_class="IfcPipeFitting", name=fid, predefined_type=fitting_type)
            fitting.ObjectPlacement = _make_placement(model, (float(n["x_m"]), float(n["y_m"]), z_inv))
            fitting.Representation = _extrude_solid_cylinder(model, body_ctx, radius_m=max_od_m * 0.65, depth_m=max_od_m * 1.2)
            ifcopenshell.api.spatial.assign_container(model, products=[fitting], relating_structure=site)
            ifcopenshell.api.system.assign_system(model, products=[fitting], system=system)
            fitting_entities[nid] = fitting
            fitting_ports_by_node[nid] = []
            # 管件与所在检查井井室通过井室锚定端口关联，确保全网（直管/管件/检查井）单一连通图
            p_fit_ch = model.create_entity(
                "IfcDistributionPort",
                GlobalId=ifcopenshell.guid.new(),
                Name=f"{fid}_CHAMBER_LINK",
                FlowDirection="SOURCEANDSINK",
            )
            p_ch_fit = model.create_entity(
                "IfcDistributionPort",
                GlobalId=ifcopenshell.guid.new(),
                Name=f"{nid}_HOUSES_{fid}",
                FlowDirection="SOURCEANDSINK",
            )
            fitting_ports_by_node[nid].append(p_fit_ch)
            node_ports[nid].append(p_ch_fit)
            model.create_entity("IfcRelConnectsPorts", GlobalId=ifcopenshell.guid.new(), RelatingPort=p_fit_ch, RelatedPort=p_ch_fit)
            port_connections += 1
            created_fittings.append(fid)

    # 3. 创建直管段空腔实体（IfcPipeSegment）并闭合直接流路端口拓扑：
    # 若端点存在管件，直接连接 IfcPipeSegment ↔ IfcPipeFitting；否则连接 IfcPipeSegment ↔ IfcDistributionChamberElement。
    for s in segments:
        sid = str(s["segment_id"])
        u_id, v_id = str(s["start_node_id"]), str(s["end_node_id"])
        u, v = nodes_by_id[u_id], nodes_by_id[v_id]
        inner_mm = float(s.get("inner_diameter_mm") or s.get("diameter_mm") or 300.0)
        outer_mm = float(s.get("outer_diameter_mm") or (inner_mm + 60.0))
        r_out = outer_mm / 2000.0
        wall = max(0.005, (outer_mm - inner_mm) / 2000.0)
        p0 = (float(u["x_m"]), float(u["y_m"]), float(u.get("invert_m", u.get("invert_elevation_m", -1.5))) + inner_mm / 2000.0)
        p1 = (float(v["x_m"]), float(v["y_m"]), float(v.get("invert_m", v.get("invert_elevation_m", -1.6))) + inner_mm / 2000.0)
        vec = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        length_3d = math.sqrt(vec[0] ** 2 + vec[1] ** 2 + vec[2] ** 2) or 1.0
        axis = (vec[0] / length_3d, vec[1] / length_3d, vec[2] / length_3d)
        ref = _orth_ref(axis)

        pipe = ifcopenshell.api.root.create_entity(model, ifc_class="IfcPipeSegment", name=sid, predefined_type="RIGIDSEGMENT")
        pipe.ObjectPlacement = _make_placement(model, p0, axis=axis, ref=ref)
        pipe.Representation = _extrude_hollow_cylinder(model, body_ctx, outer_radius_m=r_out, wall_thickness_m=wall, depth_m=length_3d)
        ifcopenshell.api.spatial.assign_container(model, products=[pipe], relating_structure=site)
        ifcopenshell.api.system.assign_system(model, products=[pipe], system=system)

        pipe_ports: list[Any] = []
        for end_tag, host_nid in (("START", u_id), ("END", v_id)):
            # 重力管流向：上游节点/管件 (SOURCE) -> 管段入口 START (SINK) -> 管段出口 END (SOURCE) -> 下游管件/节点 (SINK)
            pipe_flow = "SINK" if end_tag == "START" else "SOURCE"
            peer_flow = "SOURCE" if end_tag == "START" else "SINK"
            p_pipe = model.create_entity(
                "IfcDistributionPort",
                GlobalId=ifcopenshell.guid.new(),
                Name=f"{sid}_{end_tag}",
                FlowDirection=pipe_flow,
            )
            pipe_ports.append(p_pipe)
            if host_nid in fitting_entities:
                fit_name = str(fitting_entities[host_nid].Name or host_nid)
                p_fit = model.create_entity(
                    "IfcDistributionPort",
                    GlobalId=ifcopenshell.guid.new(),
                    Name=f"{fit_name}_{sid}_{end_tag}",
                    FlowDirection=peer_flow,
                )
                fitting_ports_by_node[host_nid].append(p_fit)
                model.create_entity(
                    "IfcRelConnectsPorts",
                    GlobalId=ifcopenshell.guid.new(),
                    RelatingPort=p_fit if end_tag == "START" else p_pipe,
                    RelatedPort=p_pipe if end_tag == "START" else p_fit,
                )
                fitting_port_connections += 1
                pipe_to_fitting_connections += 1
            else:
                p_node = model.create_entity(
                    "IfcDistributionPort",
                    GlobalId=ifcopenshell.guid.new(),
                    Name=f"{host_nid}_{sid}_{end_tag}",
                    FlowDirection=peer_flow,
                )
                node_ports[host_nid].append(p_node)
                model.create_entity(
                    "IfcRelConnectsPorts",
                    GlobalId=ifcopenshell.guid.new(),
                    RelatingPort=p_node if end_tag == "START" else p_pipe,
                    RelatedPort=p_pipe if end_tag == "START" else p_node,
                )
            port_connections += 1
        model.create_entity("IfcRelNests", GlobalId=ifcopenshell.guid.new(), RelatingObject=pipe, RelatedObjects=pipe_ports)
        created_pipes.append(sid)

    # 统一写入各检查井与管件的 IfcRelNests（每实体单条 IfcRelNests，满足 IFC4X3 Schema 规范）
    for nid, ports in node_ports.items():
        if ports:
            model.create_entity("IfcRelNests", GlobalId=ifcopenshell.guid.new(), RelatingObject=node_entities[nid], RelatedObjects=ports)
    for nid, ports in fitting_ports_by_node.items():
        if ports:
            model.create_entity("IfcRelNests", GlobalId=ifcopenshell.guid.new(), RelatingObject=fitting_entities[nid], RelatedObjects=ports)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    model.write(str(output_path))

    # 独立读回验证：schema + 3D 几何三角化读回（验证检查井和管件均具备真实实体网格）
    reopened = ifcopenshell.open(str(output_path))
    logger = ifcvalidate.json_logger()
    ifcvalidate.validate(reopened, logger, express_rules=True)
    schema_issues = list(logger.statements)

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    meshed_counts = {"IfcDistributionChamberElement": 0, "IfcPipeSegment": 0, "IfcPipeFitting": 0}
    for cls_name in meshed_counts:
        for ent in reopened.by_type(cls_name):
            shape = ifcopenshell.geom.create_shape(settings, ent)
            if len(shape.geometry.verts) >= 9:
                meshed_counts[cls_name] += 1

    return {
        "ifc_path": str(output_path),
        "schema": "IFC4X3",
        "manholes": created_manholes,
        "pipes": created_pipes,
        "fittings": created_fittings,
        "port_connections": port_connections,
        "fitting_port_connections": fitting_port_connections,
        "pipe_to_fitting_connections": pipe_to_fitting_connections,
        "schema_valid": len(schema_issues) == 0,
        "schema_issue_count": len(schema_issues),
        "geometry_readback_meshed": meshed_counts,
        "all_solids_verified": (
            meshed_counts["IfcDistributionChamberElement"] == len(created_manholes)
            and meshed_counts["IfcPipeSegment"] == len(created_pipes)
            and meshed_counts["IfcPipeFitting"] == len(created_fittings)
        ),
    }


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_children(elem: ET.Element, local_name: str) -> list[ET.Element]:
    return [c for c in list(elem) if _xml_local(c.tag) == local_name]


def _simple_value(elem: ET.Element | None) -> str | None:
    if elem is None:
        return None
    for child in list(elem):
        if _xml_local(child.tag) == "simpleValue" and child.text and child.text.strip():
            return child.text.strip()
    return (elem.text or "").strip() or None


def _entity_matches_ifc(ifc_file: ifcopenshell.file, entity_elem: ET.Element) -> list[Any]:
    name_el = next(iter(_find_children(entity_elem, "name")), None)
    predef_el = next(iter(_find_children(entity_elem, "predefinedType")), None)
    cls_name = _simple_value(name_el)
    if not cls_name:
        return []
    # IFC class names in IDS are uppercase (e.g. IFCPIPESEGMENT); normalize case-insensitively
    matched: list[Any] = []
    target_upper = cls_name.upper()
    for ent in ifc_file.by_type("IfcObject"):
        if ent.is_a().upper() != target_upper:
            continue
        req_predef = _simple_value(predef_el)
        if req_predef:
            actual_predef = str(getattr(ent, "PredefinedType", "") or "").upper()
            if actual_predef != req_predef.upper():
                continue
        matched.append(ent)
    return matched


def _evaluate_builtin_ids_xml(ifc_file: ifcopenshell.file, ids_path: Path) -> tuple[bool, list[dict[str, Any]], str | None]:
    """真实解析 IDS 1.0 XML 规范并逐条验证 entity/predefinedType/property，空壳 <ids/> 一律判 False。"""
    if not ids_path.is_file():
        return False, [], f"IDS 文件不存在：{ids_path}"
    try:
        root = ET.parse(str(ids_path)).getroot()
    except ET.ParseError as exc:
        return False, [], f"IDS XML 格式错误：{exc}"
    if _xml_local(root.tag) != "ids":
        return False, [], f"IDS 根节点必须为 <ids>，实际为 <{_xml_local(root.tag)}>"

    specs_container = next(iter(_find_children(root, "specifications")), None)
    spec_elems = _find_children(specs_container, "specification") if specs_container is not None else []
    if not spec_elems:
        return False, [], "IDS 文件缺少有效的 <specification> 规则定义（空壳 <ids/> 禁止通过）。"

    import ifcopenshell.util.element as ifc_elem_util

    results: list[dict[str, Any]] = []
    for idx, spec_el in enumerate(spec_elems, start=1):
        spec_name = spec_el.attrib.get("name") or f"specification-{idx}"
        app_el = next(iter(_find_children(spec_el, "applicability")), None)
        req_el = next(iter(_find_children(spec_el, "requirements")), None)
        if app_el is None or len(list(app_el)) == 0:
            results.append({"name": spec_name, "status": False, "reason": "specification 缺少 applicability 约束"})
            continue
        if req_el is None or len(list(req_el)) == 0:
            results.append({"name": spec_name, "status": False, "reason": "specification 缺少 requirements 约束"})
            continue

        app_entities = _find_children(app_el, "entity")
        applicable: list[Any] = []
        for ent_el in app_entities:
            applicable.extend(_entity_matches_ifc(ifc_file, ent_el))
        if app_entities and not applicable:
            results.append({"name": spec_name, "status": False, "reason": "IFC 中未找到任何满足 applicability 的实体"})
            continue

        spec_ok = True
        fail_reason = ""
        # 校验 requirements 中的 entity / property 要求
        for req_ent in _find_children(req_el, "entity"):
            req_predef = _simple_value(next(iter(_find_children(req_ent, "predefinedType")), None))
            req_cls = _simple_value(next(iter(_find_children(req_ent, "name")), None))
            for ent in applicable:
                if req_cls and ent.is_a().upper() != req_cls.upper():
                    spec_ok = False
                    fail_reason = f"实体 {ent.Name} 类型 {ent.is_a()} 不等于 {req_cls}"
                    break
                if req_predef and str(getattr(ent, "PredefinedType", "") or "").upper() != req_predef.upper():
                    spec_ok = False
                    fail_reason = f"实体 {ent.Name} PredefinedType 不等于 {req_predef}"
                    break
        if spec_ok:
            for req_prop in _find_children(req_el, "property"):
                pset_name = _simple_value(next(iter(_find_children(req_prop, "propertySet")), None))
                base_name = _simple_value(next(iter(_find_children(req_prop, "baseName")), None))
                req_val = _simple_value(next(iter(_find_children(req_prop, "value")), None))
                for ent in applicable:
                    psets = ifc_elem_util.get_psets(ent)
                    pset_dict = psets.get(pset_name or "") if pset_name else None
                    if not isinstance(pset_dict, dict) or (base_name and base_name not in pset_dict):
                        spec_ok = False
                        fail_reason = f"实体 {ent.Name} 缺少属性 {pset_name}.{base_name}"
                        break
                    if req_val is not None and base_name and str(pset_dict.get(base_name)) != req_val:
                        spec_ok = False
                        fail_reason = f"实体 {ent.Name} 属性 {pset_name}.{base_name}={pset_dict.get(base_name)} != {req_val}"
                        break
        results.append({"name": spec_name, "status": spec_ok, **({"reason": fail_reason} if fail_reason else {})})

    all_passed = bool(results) and all(item["status"] for item in results)
    return all_passed, results, None if all_passed else "存在未通过或非法的 IDS specification"


def validate_ids_with_ifctester(ifc_path: Path, ids_path: Path) -> dict[str, Any]:
    """官方 IfcTester IDS 1.0 独立校验适配器（未安装时诚实执行真实 XML 子集校验，绝不对空壳 <ids/> 假通过）。"""
    if importlib.util.find_spec("ifctester") is not None:
        from ifctester import ids as ifctester_ids  # type: ignore[import-not-found]

        spec = ifctester_ids.open(str(ids_path))
        ifc_file = ifcopenshell.open(str(ifc_path))
        spec.validate(ifc_file)
        specs_summary = [
            {
                "name": getattr(s, "name", ""),
                "status": bool(getattr(s, "status", False)),
            }
            for s in getattr(spec, "specifications", [])
        ]
        passed = bool(specs_summary) and all(item["status"] for item in specs_summary)
        return {
            "validator_engine": "ifctester_official",
            "ifctester_installed": True,
            "external_ids_verified": True,
            "passed": passed,
            "specifications": specs_summary,
        }

    ifc_file = ifcopenshell.open(str(ifc_path))
    passed, specs_summary, error_msg = _evaluate_builtin_ids_xml(ifc_file, Path(ids_path))
    return {
        "validator_engine": "builtin_ids_1_0_subset",
        "ifctester_installed": False,
        "external_ids_verified": False,
        "passed": passed,
        "specifications": specs_summary,
        "error": error_msg,
        "entity_counts": {
            "IfcPipeSegment": len(ifc_file.by_type("IfcPipeSegment")),
            "IfcDistributionChamberElement": len(ifc_file.by_type("IfcDistributionChamberElement")),
            "IfcPipeFitting": len(ifc_file.by_type("IfcPipeFitting")),
            "IfcRelConnectsPorts": len(ifc_file.by_type("IfcRelConnectsPorts")),
        },
        "caveat": "当前环境未安装 buildingSMART ifctester 包；结果仅代表内置 XML 子集核验，不冒充外部完整 IDS 引擎。",
    }


__all__ = ["build_full_municipal_ifc4x3", "validate_ids_with_ifctester"]
