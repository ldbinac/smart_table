"""工作流节点 ID 持久化与引用重写工具。

保存工作流时会删除旧节点并重建。早期实现总是重新生成 UUID，导致配置中
`{{node_outputs.<old_id>.result}}` 之类的模板引用失效。这里统一处理：

- 前端传入合法 UUID 时直接保留，避免任何引用失效；
- 前端传入临时 ID / 重复 ID 时生成新 UUID，并重写所有引用；
- 结构体引用（next_nodes、条件分支、循环节点）与字符串模板引用同时处理。
"""
import re
import uuid
from typing import Any, Dict, List, Tuple

_NODE_OUTPUT_DOT_PATTERN = re.compile(
    r'(node_outputs)\.([A-Za-z0-9_-]+)',
    re.IGNORECASE,
)
_NODE_OUTPUT_BRACKET_PATTERN = re.compile(
    r'(node_outputs)\[(["\'])([^"\']+)\2\]',
    re.IGNORECASE,
)


def normalize_uuid(value: Any) -> str | None:
    """将合法 UUID 规范化为字符串，非法值返回 None。"""
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def _remap_node_output_reference(match: re.Match, id_map: Dict[str, str]) -> str:
    old_id = match.group(3) if match.lastindex and match.lastindex >= 3 else match.group(2)
    new_id = id_map.get(str(old_id))
    if not new_id:
        return match.group(0)

    if match.re is _NODE_OUTPUT_BRACKET_PATTERN:
        return f'{match.group(1)}[{match.group(2)}{new_id}{match.group(2)}]'
    return f'{match.group(1)}.{new_id}'


def _remap_string(value: str, id_map: Dict[str, str]) -> str:
    value = _NODE_OUTPUT_DOT_PATTERN.sub(lambda m: _remap_node_output_reference(m, id_map), value)
    value = _NODE_OUTPUT_BRACKET_PATTERN.sub(lambda m: _remap_node_output_reference(m, id_map), value)
    return value


def remap_node_references(value: Any, id_map: Dict[str, str]) -> Any:
    """递归重写节点引用（结构体 ID 与字符串模板中的节点 ID）。"""
    if isinstance(value, str):
        return _remap_string(value, id_map)

    if isinstance(value, list):
        return [remap_node_references(item, id_map) for item in value]

    if not isinstance(value, dict):
        return value

    result: Dict[str, Any] = {}
    for key, item in value.items():
        if key == 'next_nodes' and isinstance(item, list):
            result[key] = [
                id_map.get(str(node_id), str(node_id)) if not isinstance(node_id, (dict, list)) else remap_node_references(node_id, id_map)
                for node_id in item
            ]
        elif key == 'branches' and isinstance(item, list):
            branches = []
            for branch in item:
                if not isinstance(branch, dict):
                    branches.append(remap_node_references(branch, id_map))
                    continue
                updated = remap_node_references(branch, id_map)
                target_id = updated.get('target_node_id')
                if target_id is not None and not isinstance(target_id, (dict, list)):
                    updated['target_node_id'] = id_map.get(str(target_id), str(target_id))
                branches.append(updated)
            result[key] = branches
        elif key == 'data_source' and isinstance(item, dict):
            updated = remap_node_references(item, id_map)
            node_id = updated.get('node_id')
            if node_id is not None and not isinstance(node_id, (dict, list)):
                updated['node_id'] = id_map.get(str(node_id), str(node_id))
            result[key] = updated
        elif key == 'loop_body_nodes' and isinstance(item, list):
            body_nodes = []
            for body_node in item:
                updated = remap_node_references(body_node, id_map)
                if isinstance(updated, dict) and 'id' in updated:
                    updated['id'] = id_map.get(str(updated['id']), str(updated['id']))
                body_nodes.append(updated)
            result[key] = body_nodes
        else:
            result[key] = remap_node_references(item, id_map)

    return result


def prepare_nodes_for_persistence(
    nodes: List[Dict[str, Any]],
    reserved_ids: set[str] | None = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """准备要落库的节点配置。

    Args:
        nodes: 前端提交的节点配置
        reserved_ids: 其他工作流已占用的节点 ID，保留 ID 时需避开这些值

    Returns:
        (node_configs, id_map)：node_configs 中每个节点都有稳定的 UUID id，
        且所有引用已按 id_map 重写。
    """
    prepared: List[Dict[str, Any]] = []
    id_map: Dict[str, str] = {}
    used_ids: set[str] = set(reserved_ids or set())

    for index, node_data in enumerate(nodes or []):
        if not isinstance(node_data, dict):
            continue

        original_id = node_data.get('id')
        original_key = str(original_id) if original_id is not None else None
        node_id = normalize_uuid(original_id) if original_id is not None else None
        if node_id and node_id in used_ids:
            node_id = None
        if not node_id:
            node_id = str(uuid.uuid4())
            while node_id in used_ids:
                node_id = str(uuid.uuid4())

        used_ids.add(node_id)
        # 重复 original_id 时保持首次映射，避免引用指向后出现的重复节点
        if original_key is not None and original_key not in id_map:
            id_map[original_key] = node_id

        item = dict(node_data)
        item['id'] = node_id
        prepared.append(item)

    for item in prepared:
        item['config'] = remap_node_references(item.get('config', {}), id_map)
        item['next_nodes'] = [
            id_map.get(str(node_id), str(node_id))
            for node_id in item.get('next_nodes', [])
        ]

    return prepared, id_map
