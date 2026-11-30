"""
系统级操作日志审计中间件（精简版）。

只把没有专有日志的变更操作写入全局 OperationLog，只记录关键字段摘要：
- 自动识别动作（create/update/delete/enable/disable/install/...）与实体类型；
- 请求前抓取旧值摘要，请求后抓取请求体/响应体中的关键字段作为新值摘要；
- 兼容 UUID 实体（entity_id）与字符串实体标识（entity_key，如插件 ID）；
- 即使请求返回错误也会落库，并标记 status=failure，保证审计链完整；
- 记录失败不会影响业务请求。

以下操作已写入专有日志，不重复写入全局操作日志：
- 记录变更 -> record_history；
- 文档版本 -> document_versions；
- 插件运行 -> plugin_run_logs；
- 第三方应用 -> api_app_audit_logs。

已有的 @operation_log 装饰器 / AdminService.log_operation 会设置 g.audit_skip，
避免同一操作产生重复日志。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from flask import Flask, current_app, g, request, Response

from app.utils.decorators._utils import get_client_ip, get_user_agent

REDACTED = '***REDACTED***'
_SENSITIVE_KEY_RE = re.compile(
    r'password|secret|token|api[_-]?key|private[_-]?key|authorization|credential|cookie|session[_-]?id',
    re.IGNORECASE,
)
_MAX_STRING = 4000
_MAX_ITEMS = 200
_MAX_DEPTH = 8

# 全局操作日志只保留关键字段摘要，完整数据由各业务表 / 专有日志保存。
_SUMMARY_FIELDS = (
    'id', 'name', 'title', 'description', 'icon', 'color', 'status', 'state',
    'enabled', 'starred', 'is_default', 'role', 'key', 'scope', 'template_key',
    'base_id', 'table_id', 'field_id', 'view_id', 'dashboard_id', 'folder_id',
    'share_id', 'user_id', 'app_name',
)
# 文档只记录名称（创建 / 删除 / 重命名），不记录正文与版本内容。
_SUMMARY_FIELDS_BY_ENTITY = {
    'document': ('id', 'name'),
    'document_version': (),
    'plugin': ('id', 'name', 'status', 'enabled', 'scope', 'base_id'),
    'config': ('id', 'key', 'value'),
    'email_template': ('id', 'template_key', 'name', 'subject'),
}

_MUTATING_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}

# 只审计这些路径前缀下的变更请求；第三方应用的变更由 api_app_audit_logs 单独记录。
_AUDIT_PATH_PREFIXES = (
    '/api/bases', '/api/tables', '/api/fields', '/api/views',
    '/api/documents', '/api/dashboards', '/api/dashboard-shares',
    '/api/table-folders', '/api/table-shares', '/api/form-shares', '/api/shares',
    '/api/import', '/api/export', '/api/plugins', '/api/admin',
)

# 已有专有日志、或不属于增删改的端点：不写入全局操作日志。
_SKIP_ENDPOINTS = {
    # record_history 表记录每次记录变更
    'create_record', 'batch_create_records', 'update_record', 'batch_update_records',
    'delete_record', 'batch_delete_records', 'update_record_link', 'delete_record_link',
    'create_and_link_record', 'create_child_record', 'create_record_comment',
    'update_record_comment', 'delete_record_comment', 'follow_record',
    # 导入写入的记录同样由 record_history 记录
    'import_data', 'import_json',
    # document_versions 表记录版本数据
    'create_version', 'restore_version', 'delete_version',
    # plugin_run_logs 表记录插件调用 / 运行
    'run_plugin', 'call_plugin_endpoint', 'proxy_plugin_request',
    # api_app_audit_logs 表记录第三方应用操作
    'create_app', 'update_app', 'delete_app', 'reset_secret', 'revoke_app_tokens',
    'token',
    # 文档内容导出等非增删改操作
    'export_pdf',
}

# 语义上是查询/校验的 POST 接口，不需要写入操作日志。
_NON_MUTATING_ENDPOINTS = {
    'validate_field_value', 'preview_import', 'analyze_import_file',
    'analyze_excel_for_table', 'get_sandbox_url', 'validate_form_share',
    'get_captcha', 'search_members_for_form', 'compute_formulas',
    'get_record_history', 'get_table_history', 'batch_get_record_links',
    'get_record_links', 'search_linkable_records', 'list_record_comments',
    'get_linked_records_detail', 'get_import_task', 'get_view_tree_records',
    'get_convertible_types', 'get_field_types', 'get_field_type_detail',
    'get_view_types', 'get_linked_records_detail', 'get_sandbox_url',
}

_ACTION_BY_METHOD = {'POST': 'create', 'PUT': 'update', 'PATCH': 'update', 'DELETE': 'delete'}

# 更新/删除类动作才需要抓取旧值；创建类动作没有旧值。
_SNAPSHOT_ACTIONS = {
    'update', 'delete', 'change_role', 'reset', 'reset_password', 'reset_secret',
    'revoke_tokens', 'restore', 'reorder', 'transfer', 'set_default', 'disable',
    'enable', 'uninstall', 'rollback', 'config_change', 'star', 'unstar', 'verify',
}

_ID_ARGS_BY_ENTITY = {
    'base': ('base_id',),
    'base_member': ('user_id', 'base_id'),
    'table': ('table_id', 'base_id'),
    'table_folder': ('folder_id', 'base_id'),
    'field': ('field_id', 'table_id'),
    'record': ('record_id', 'table_id'),
    'view': ('view_id', 'table_id'),
    'document': ('doc_id', 'document_id', 'base_id'),
    'document_version': ('version_id', 'doc_id'),
    'dashboard': ('dashboard_id', 'base_id'),
    'widget': ('widget_id', 'dashboard_id'),
    'share': ('share_id', 'base_id', 'dashboard_id'),
    'table_share': ('share_id', 'table_id'),
    'form_share': ('share_id', 'table_id'),
    'form_submission': ('share_id', 'table_id'),
    'plugin': ('plugin_id',),
    'oauth_app': ('app_id',),
    'config': ('key',),
    'email_template': ('template_key',),
    'user': ('user_id',),
}

_RESPONSE_ID_KEYS = ('id', 'base_id', 'table_id', 'field_id', 'record_id', 'view_id',
                     'doc_id', 'document_id', 'dashboard_id', 'widget_id', 'folder_id',
                     'share_id', 'plugin_id', 'app_id')


@dataclass(frozen=True)
class AuditRule:
    entity_type: str
    action: Optional[str] = None
    id_arg: Optional[str] = None


# 端点名（蓝图函数名）-> 审计规则。未列出的变更端点按路径前缀推断实体类型、按 HTTP 方法推断动作。
_ENDPOINT_RULES: Dict[str, AuditRule] = {
    # Base 及成员
    'create_base': AuditRule('base', 'create'),
    'update_base': AuditRule('base', 'update', 'base_id'),
    'delete_base': AuditRule('base', 'delete', 'base_id'),
    'toggle_star': AuditRule('base', id_arg='base_id'),
    'add_member': AuditRule('base_member', 'create', 'base_id'),
    'batch_add_members': AuditRule('base_member', 'create', 'base_id'),
    'update_member': AuditRule('base_member', 'change_role', 'base_id'),
    'remove_member': AuditRule('base_member', 'delete', 'base_id'),
    'transfer_ownership': AuditRule('base', 'transfer', 'base_id'),
    'copy_base': AuditRule('base', 'duplicate', 'base_id'),
    # 数据表 / 分组
    'create_table': AuditRule('table', 'create', 'base_id'),
    'update_table': AuditRule('table', 'update', 'table_id'),
    'delete_table': AuditRule('table', 'delete', 'table_id'),
    'reorder_tables': AuditRule('table', 'reorder', 'base_id'),
    'duplicate_table': AuditRule('table', 'duplicate', 'table_id'),
    'create_table_folder': AuditRule('table_folder', 'create', 'base_id'),
    'update_table_folder': AuditRule('table_folder', 'update', 'folder_id'),
    'delete_table_folder': AuditRule('table_folder', 'delete', 'folder_id'),
    # 字段 / 记录 / 视图（数据表内部结构）
    'create_field': AuditRule('field', 'create', 'table_id'),
    'update_field': AuditRule('field', 'update', 'field_id'),
    'delete_field': AuditRule('field', 'delete', 'field_id'),
    'reorder_fields': AuditRule('field', 'reorder', 'table_id'),
    'duplicate_field': AuditRule('field', 'duplicate', 'field_id'),
    'create_link_field': AuditRule('field', 'create', 'table_id'),
    'update_link_field': AuditRule('field', 'update', 'field_id'),
    'delete_link_field': AuditRule('field', 'delete', 'field_id'),
    'create_record': AuditRule('record', 'create', 'table_id'),
    'batch_create_records': AuditRule('record', 'create', 'table_id'),
    'update_record': AuditRule('record', 'update', 'record_id'),
    'batch_update_records': AuditRule('record', 'update', 'table_id'),
    'delete_record': AuditRule('record', 'delete', 'record_id'),
    'batch_delete_records': AuditRule('record', 'delete', 'table_id'),
    'update_record_link': AuditRule('record', 'update', 'record_id'),
    'delete_record_link': AuditRule('record', 'delete', 'record_id'),
    'create_and_link_record': AuditRule('record', 'create', 'table_id'),
    'create_child_record': AuditRule('record', 'create', 'table_id'),
    'create_record_comment': AuditRule('record', 'create', 'record_id'),
    'update_record_comment': AuditRule('record', 'update', 'record_id'),
    'delete_record_comment': AuditRule('record', 'delete', 'record_id'),
    'follow_record': AuditRule('record', 'update', 'record_id'),
    'create_view': AuditRule('view', 'create', 'table_id'),
    'update_view': AuditRule('view', 'update', 'view_id'),
    'delete_view': AuditRule('view', 'delete', 'view_id'),
    'duplicate_view': AuditRule('view', 'duplicate', 'view_id'),
    'reorder_views': AuditRule('view', 'reorder', 'table_id'),
    'set_default_view': AuditRule('view', 'set_default', 'view_id'),
    'auto_create_parent_field': AuditRule('field', 'create', 'table_id'),
    # 文档 / 版本
    'create_document': AuditRule('document', 'create', 'base_id'),
    'update_document': AuditRule('document', 'update', 'doc_id'),
    'delete_document': AuditRule('document', 'delete', 'doc_id'),
    'export_pdf': AuditRule('document', 'export', 'doc_id'),
    'create_version': AuditRule('document_version', 'create', 'doc_id'),
    'restore_version': AuditRule('document_version', 'restore', 'version_id'),
    'delete_version': AuditRule('document_version', 'delete', 'version_id'),
    # 仪表盘 / 组件
    'create_base_dashboard': AuditRule('dashboard', 'create', 'base_id'),
    'update_dashboard': AuditRule('dashboard', 'update', 'dashboard_id'),
    'delete_dashboard': AuditRule('dashboard', 'delete', 'dashboard_id'),
    'add_widget': AuditRule('widget', 'create', 'dashboard_id'),
    'update_widgets_batch': AuditRule('widget', 'update', 'dashboard_id'),
    'update_widget': AuditRule('widget', 'update', 'widget_id'),
    'delete_widget': AuditRule('widget', 'delete', 'widget_id'),
    'update_layout': AuditRule('dashboard', 'update', 'dashboard_id'),
    'duplicate_dashboard': AuditRule('dashboard', 'duplicate', 'dashboard_id'),
    'set_default_dashboard': AuditRule('dashboard', 'set_default', 'dashboard_id'),
    # 分享
    'create_share': AuditRule('share', 'create', 'base_id'),
    'handle_share': AuditRule('share', id_arg='share_id'),
    'create_table_share': AuditRule('table_share', 'create', 'table_id'),
    'handle_table_share': AuditRule('table_share', id_arg='share_id'),
    'remove_table_share_member': AuditRule('table_share', 'delete', 'share_id'),
    'join_table_share': AuditRule('table_share', 'join', 'share_id'),
    'create_form_share': AuditRule('form_share', 'create', 'table_id'),
    'update_form_share': AuditRule('form_share', 'update', 'share_id'),
    'delete_form_share': AuditRule('form_share', 'delete', 'share_id'),
    'submit_form': AuditRule('form_submission', 'submit', 'share_id'),
    'create_dashboard_share': AuditRule('share', 'create', 'dashboard_id'),
    'delete_dashboard_share': AuditRule('share', 'delete', 'share_id'),
    'deactivate_dashboard_share': AuditRule('share', 'disable', 'share_id'),
    # 导入导出
    'import_data': AuditRule('record', 'import', 'table_id'),
    'import_json': AuditRule('record', 'import', 'table_id'),
    'create_table_from_excel': AuditRule('table', 'import', 'base_id'),
    'export_data': AuditRule('table', 'export', 'table_id'),
    'export_excel': AuditRule('table', 'export', 'table_id'),
    'export_csv': AuditRule('table', 'export', 'table_id'),
    'export_json': AuditRule('table', 'export', 'table_id'),
    # 插件
    'upload_plugin': AuditRule('plugin', 'install'),
    'set_plugin_status': AuditRule('plugin', id_arg='plugin_id'),
    'rollback_plugin': AuditRule('plugin', 'rollback', 'plugin_id'),
    'uninstall_plugin': AuditRule('plugin', 'uninstall', 'plugin_id'),
    'install_to_base': AuditRule('plugin', 'install', 'plugin_id'),
    'set_installation_enabled': AuditRule('plugin', id_arg='plugin_id'),
    'uninstall_from_base': AuditRule('plugin', 'uninstall', 'plugin_id'),
    'set_plugin_config': AuditRule('plugin', 'config_change', 'plugin_id'),
    'run_plugin': AuditRule('plugin', 'run', 'plugin_id'),
    'call_plugin_endpoint': AuditRule('plugin', 'call', 'plugin_id'),
    'proxy_plugin_request': AuditRule('plugin', 'call', 'plugin_id'),
    # 系统配置与用户管理
    'create_user': AuditRule('user', 'create'),
    'update_user': AuditRule('user', 'update', 'user_id'),
    'delete_user': AuditRule('user', 'delete', 'user_id'),
    'update_user_status': AuditRule('user', id_arg='user_id'),
    'reset_user_password': AuditRule('user', 'reset_password', 'user_id'),
    'update_settings': AuditRule('config', 'config_change'),
    'verify_email_config': AuditRule('config', 'verify'),
    'send_test_email': AuditRule('config', 'test'),
    'update_email_template': AuditRule('email_template', 'update', 'template_key'),
    'reset_email_template': AuditRule('email_template', 'reset', 'template_key'),
    'clear_email_queue_stats': AuditRule('config', 'delete'),
    # 第三方应用
    'create_app': AuditRule('oauth_app', 'create'),
    'update_app': AuditRule('oauth_app', 'update', 'app_id'),
    'delete_app': AuditRule('oauth_app', 'delete', 'app_id'),
    'reset_secret': AuditRule('oauth_app', 'reset_secret', 'app_id'),
    'revoke_app_tokens': AuditRule('oauth_app', 'revoke_tokens', 'app_id'),
}

_PREFIX_ENTITY_TYPES = (
    ('/api/oauth/apps', 'oauth_app'),
    ('/api/plugins', 'plugin'),
    ('/api/admin/email', 'config'),
    ('/api/admin', 'config'),
    ('/api/documents', 'document'),
    ('/api/dashboards', 'dashboard'),
    ('/api/dashboard-shares', 'share'),
    ('/api/table-folders', 'table_folder'),
    ('/api/table-shares', 'table_share'),
    ('/api/form-shares', 'form_share'),
    ('/api/shares', 'share'),
    ('/api/fields', 'field'),
    ('/api/records', 'record'),
    ('/api/views', 'view'),
    ('/api/tables', 'table'),
    ('/api/bases', 'base'),
    ('/api/import', 'record'),
    ('/api/export', 'table'),
)


def _jsonable(value: Any, key: Optional[str] = None, depth: int = 0) -> Any:
    """把任意值转换成可 JSON 序列化、脱敏且体积受限的结构。"""
    if key and _SENSITIVE_KEY_RE.search(str(key)):
        return REDACTED
    if depth > _MAX_DEPTH:
        return '<max depth>'
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= _MAX_STRING else value[:_MAX_STRING] + '...<truncated>'
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Enum):
        return _jsonable(value.value, key, depth + 1)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return f'<bytes:{len(value)}>'
    if isinstance(value, dict):
        return {
            str(k): _jsonable(v, str(k), depth + 1)
            for k, v in list(value.items())[:_MAX_ITEMS]
        }
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v, key, depth + 1) for v in list(value)[:_MAX_ITEMS]]
    # SQLAlchemy 模型：按列序列化，密码 / 密钥列自动脱敏
    table = getattr(value, '__table__', None)
    if table is not None:
        result = {}
        for column in table.columns:
            try:
                result[column.name] = _jsonable(getattr(value, column.name), column.name, depth + 1)
            except Exception:
                result[column.name] = None
        return result
    return str(value)


def _summarize(value: Any, entity_type: str) -> Any:
    """只保留审计所需的关键字段，正文/版本内容等大字段不进入全局日志。"""
    fields = _SUMMARY_FIELDS_BY_ENTITY.get(entity_type, _SUMMARY_FIELDS)
    if not isinstance(value, dict):
        return value
    if entity_type == 'config' and 'configs' in value:
        configs = value['configs']
        if isinstance(configs, list):
            return {'configs': [_summarize(item, entity_type) for item in configs]}
    if entity_type == 'plugin' and 'files' in value:
        return {k: v for k, v in value.items() if k in fields or k == 'files'}
    return {k: v for k, v in value.items() if k in fields}


def _request_payload() -> Dict[str, Any]:
    data = request.get_json(silent=True)
    if data is None and request.form:
        data = request.form.to_dict(flat=True)
    if not isinstance(data, dict):
        data = {'value': data} if data is not None else {}
    if request.files:
        data['files'] = [f.filename for f in request.files.values()]
    return _jsonable(data)  # type: ignore[return-value]


def _response_data(response: Response) -> Any:
    if not response.is_json:
        return None
    try:
        body = response.get_json(silent=True)
    except Exception:
        return None
    if isinstance(body, dict):
        return body.get('data')
    return body


def _endpoint_name() -> str:
    return (request.endpoint or '').rsplit('.', 1)[-1]


def _resolve_rule() -> Optional[AuditRule]:
    if request.method not in _MUTATING_METHODS:
        return None
    if not request.path.startswith(_AUDIT_PATH_PREFIXES):
        return None
    endpoint = _endpoint_name()
    if endpoint in _NON_MUTATING_ENDPOINTS or endpoint in _SKIP_ENDPOINTS:
        return None

    rule = _ENDPOINT_RULES.get(endpoint)
    if rule:
        return rule
    for prefix, entity_type in _PREFIX_ENTITY_TYPES:
        if request.path.startswith(prefix):
            return AuditRule(entity_type=entity_type)
    return None


def _resolve_action(rule: AuditRule, payload: Dict[str, Any]) -> str:
    if rule.action:
        return rule.action
    endpoint = _endpoint_name()
    value = payload.get('status') or payload.get('state')
    if endpoint == 'set_plugin_status':
        return 'enable' if value in ('enabled', 'installed') else 'disable'
    if endpoint == 'set_installation_enabled' or endpoint == 'toggle_star':
        flag = payload.get('enabled', payload.get('starred'))
        if endpoint == 'set_installation_enabled':
            return 'enable' if flag else 'disable'
        return 'star' if flag else 'unstar'
    if endpoint == 'update_user_status':
        return 'activate' if value in ('active', 'enabled') else 'suspend'
    return _ACTION_BY_METHOD.get(request.method, 'update')


def _model_for_arg(arg: str):
    """延迟导入模型，避免模块初始化阶段循环依赖。"""
    from app.models import (
        Base, BaseMember, Table, TableFolder, Field, Record, View, Document,
        DocumentVersion, Dashboard, BaseShare, TableShare, FormShare,
        SystemConfig, Plugin, PluginInstallation, PluginConfig,
        OAuthApp, User, EmailTemplate,
    )
    from app.models.dashboard import DashboardWidget
    return {
        'base_id': (Base,),
        'user_id': (User, BaseMember),
        'table_id': (Table,),
        'folder_id': (TableFolder,),
        'field_id': (Field,),
        'record_id': (Record,),
        'view_id': (View,),
        'doc_id': (Document,),
        'document_id': (Document,),
        'version_id': (DocumentVersion,),
        'dashboard_id': (Dashboard,),
        'widget_id': (DashboardWidget,),
        'share_id': (BaseShare, TableShare, FormShare),
        'key': (SystemConfig,),
        'template_key': (EmailTemplate,),
        'plugin_id': (Plugin, PluginInstallation, PluginConfig),
        'app_id': (OAuthApp,),
    }.get(arg, ())


def _snapshot_old_value(rule: AuditRule, action: str, view_args: Dict[str, Any],
                        payload: Dict[str, Any]) -> Optional[dict]:
    if action not in _SNAPSHOT_ACTIONS:
        return None
    from app.extensions import db

    endpoint = _endpoint_name()
    if endpoint == 'update_settings':
        keys = [c.get('key') for c in (payload.get('configs') or [])
                if isinstance(c, dict) and c.get('key')]
        from app.models import SystemConfig
        return {key: _summarize(_jsonable(SystemConfig.query.filter_by(key=key).first(), key), 'config')
                for key in keys} or None

    if endpoint == 'set_plugin_config':
        from app.models import PluginConfig
        rows = PluginConfig.query.filter_by(
            plugin_id=view_args.get('plugin_id'),
            scope=payload.get('scope', 'global'),
        ).all()
        return [_summarize(_jsonable(row), 'plugin') for row in rows] or None

    if endpoint == 'set_installation_enabled':
        from app.models import PluginInstallation
        row = PluginInstallation.query.filter_by(
            plugin_id=view_args.get('plugin_id'), base_id=payload.get('base_id')
        ).first()
        return _summarize(_jsonable(row), 'plugin') if row else None

    if endpoint in ('update_email_template', 'reset_email_template'):
        from app.models import EmailTemplate
        row = EmailTemplate.query.filter_by(
            template_key=view_args.get('template_key')
        ).first()
        return _summarize(_jsonable(row), 'email_template') if row else None

    candidates = []
    if rule.id_arg:
        candidates.append(rule.id_arg)
    candidates.extend(_ID_ARGS_BY_ENTITY.get(rule.entity_type, ()))
    candidates.extend(view_args.keys())

    for arg in candidates:
        if arg not in view_args:
            continue
        raw_id = view_args[arg]
        for model in _model_for_arg(arg):
            try:
                obj = db.session.get(model, raw_id)
            except Exception:
                obj = None
            if obj is not None:
                snapshot = _summarize(_jsonable(obj), rule.entity_type)
                if isinstance(snapshot, dict):
                    snapshot.setdefault('id', str(raw_id))
                    snapshot['_id_field'] = arg
                    return snapshot
                return {arg: snapshot, 'id': str(raw_id)}
    return None


def _resolve_identifiers(rule: AuditRule, action: str, view_args: Dict[str, Any],
                         payload: Dict[str, Any], response_data: Any
                         ) -> Tuple[Optional[uuid.UUID], Optional[str]]:
    raw_id = None
    # 创建类操作优先使用响应中新实体的 ID
    if isinstance(response_data, dict) and action in ('create', 'duplicate', 'import'):
        for key in _RESPONSE_ID_KEYS:
            if response_data.get(key):
                raw_id = response_data[key]
                break

    candidates = []
    if rule.id_arg:
        candidates.append(rule.id_arg)
    candidates.extend(_ID_ARGS_BY_ENTITY.get(rule.entity_type, ()))
    if isinstance(response_data, dict):
        candidates.extend(_RESPONSE_ID_KEYS)

    if raw_id is None:
        for key in candidates:
            if view_args.get(key):
                raw_id = view_args[key]
                break
    if raw_id is None:
        for key in candidates:
            if isinstance(payload, dict) and payload.get(key):
                raw_id = payload[key]
                break

    if raw_id is None:
        return None, None

    entity_key = str(raw_id)
    try:
        parsed = uuid.UUID(entity_key)
    except (ValueError, AttributeError, TypeError):
        parsed = None
    return parsed, entity_key


def _capture_old_values() -> None:
    g.audit_rule = None
    rule = _resolve_rule()
    if rule is None:
        return
    try:
        payload = _request_payload()
        action = _resolve_action(rule, payload)
        old_value = _snapshot_old_value(rule, action, request.view_args or {}, payload)

        # 文档：只在名称被创建 / 删除 / 重命名时记录，正文与版本内容不入全局日志
        if _endpoint_name() == 'update_document':
            old_name = (old_value or {}).get('name')
            if 'name' not in payload or payload['name'] == old_name:
                g.audit_rule = None
                return

        g.audit_rule = rule
        g.audit_action = action
        g.audit_old_value = old_value
    except Exception:
        g.audit_rule = None
        current_app.logger.exception('[operation-audit] 抓取旧值失败')


def _write_operation_log(response: Response) -> Response:
    rule = getattr(g, 'audit_rule', None)
    if rule is None or getattr(g, 'audit_skip', False):
        return response
    g.audit_rule = None  # 同一请求只记录一次

    try:
        from app.extensions import db
        from app.models.log import OperationLog

        payload = _request_payload()
        response_data = _response_data(response)
        action = getattr(g, 'audit_action', None) or _resolve_action(rule, payload)
        entity_id, entity_key = _resolve_identifiers(
            rule, action, request.view_args or {}, payload, response_data
        )

        # 摘要模式：只保留关键字段，避免正文 / 版本 / 大对象写入全局日志
        new_value: Dict[str, Any] = _summarize(payload, rule.entity_type)
        if isinstance(response_data, dict):
            for key, value in _summarize(response_data, rule.entity_type).items():
                new_value.setdefault(key, value)

        status = 'success' if response.status_code < 400 else 'failure'
        if status == 'failure':
            new_value['status_code'] = response.status_code

        user_id = getattr(g, 'current_user_id', None)
        OperationLog.log(
            user_id=user_id,
            action=action,
            entity_type=rule.entity_type,
            entity_id=entity_id,
            entity_key=entity_key,
            old_value=getattr(g, 'audit_old_value', None),
            new_value=new_value,
            ip_address=get_client_ip()[:45],
            user_agent=get_user_agent(),
            status=status,
        )
        db.session.commit()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        current_app.logger.exception('[operation-audit] 写入操作日志失败')

    return response


def register_operation_audit(app: Flask) -> None:
    """注册系统级操作日志审计钩子。"""
    app.before_request(_capture_old_values)
    app.after_request(_write_operation_log)
