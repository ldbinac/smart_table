"""
装饰器模块
提供认证、权限检查、速率限制、操作日志等装饰器
"""
import json
import time
from functools import wraps
from typing import Callable, List, Optional, Union, Any, Dict

from flask import request, g
from flask_jwt_extended import verify_jwt_in_request, get_jwt_identity, get_jwt

from app.i18n import translate
from app.extensions import cache
from app.utils.response import forbidden_response, unauthorized_response, error_response
from app.utils.decorators._utils import get_client_ip, get_user_agent


# 登录失败记录存储（内存存储，生产环境建议使用 Redis）

def operation_log(
    action: str,
    entity_type: str,
    entity_id_field: Optional[str] = None,
    capture_old_value: bool = False,
    capture_new_value: bool = True
) -> Callable:
    """
    操作日志装饰器
    自动记录管理员操作日志，包括用户 ID、操作类型、实体信息、IP 地址等
    
    使用示例:
        @admin_bp.route('/users/<user_id>', methods=['PUT'])
        @jwt_required
        @admin_required
        @operation_log(
            action='update',
            entity_type='user',
            entity_id_field='user_id',
            capture_old_value=True,
            capture_new_value=True
        )
        def update_user(user_id):
            # 视图函数代码
            return success_response(data=user_info)
    
    Args:
        action: 操作类型 (create, update, delete, suspend, activate 等)
        entity_type: 实体类型 (user, config, table, field 等)
        entity_id_field: 从路由参数或请求数据中获取 entity_id 的字段名
                        如果为 None，则尝试从 view_args 中获取
        capture_old_value: 是否捕获旧值（需要在 g 中预先设置 old_value）
        capture_new_value: 是否捕获新值（从视图函数的返回值中提取）
    
    Returns:
        装饰器函数
    """
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            from flask import current_app
            from app.models.log import OperationLog, AdminActionType, EntityType
            from uuid import UUID

            # 该操作已由此装饰器显式记录，避免审计中间件重复写入
            g.audit_skip = True

            # 执行视图函数
            response = fn(*args, **kwargs)
            
            try:
                # 获取当前用户 ID
                user_id = g.get('current_user_id')
                if not user_id:
                    current_app.logger.warning('operation_log: 未找到当前用户 ID')
                    return response
                
                # 视图可能返回 (Response, status_code) 元组
                response_obj = response[0] if isinstance(response, tuple) and response else response
                response_data = None
                if hasattr(response_obj, 'get_json'):
                    body = response_obj.get_json(silent=True)
                    if isinstance(body, dict):
                        response_data = body.get('data')
                elif isinstance(response_obj, dict):
                    response_data = response_obj.get('data')

                id_fields = [entity_id_field] if entity_id_field else [
                    'id', 'user_id', 'app_id', 'base_id', 'table_id', 'field_id',
                    'record_id', 'doc_id', 'dashboard_id', 'plugin_id'
                ]
                sources = [kwargs, request.view_args or {}]
                if request.is_json:
                    sources.append(request.get_json(silent=True) or {})
                if isinstance(response_data, dict):
                    sources.append(response_data)

                raw_entity_id = None
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    for id_field in id_fields:
                        if source.get(id_field):
                            raw_entity_id = source[id_field]
                            break
                    if raw_entity_id is not None:
                        break

                parsed_entity_id = None
                entity_key = None
                if raw_entity_id is not None:
                    entity_key = str(raw_entity_id)
                    try:
                        parsed_entity_id = UUID(entity_key)
                    except (ValueError, TypeError, AttributeError):
                        parsed_entity_id = None

                # 获取旧值
                old_value = None
                if capture_old_value and hasattr(g, 'old_value'):
                    old_value = g.old_value

                # 获取新值
                new_value = response_data if capture_new_value else None

                # 获取 IP 地址和 User-Agent
                ip_address = get_client_ip()
                user_agent = get_user_agent()

                # 创建操作日志记录
                OperationLog.log(
                    user_id=UUID(user_id) if isinstance(user_id, str) else user_id,
                    action=action,
                    entity_type=entity_type,
                    entity_id=parsed_entity_id,
                    entity_key=entity_key,
                    old_value=old_value,
                    new_value=new_value,
                    ip_address=ip_address,
                    user_agent=user_agent
                )
                
                # 提交数据库会话
                from app.extensions import db
                db.session.commit()
                
                current_app.logger.info(
                    f'操作日志已记录：user_id={user_id}, action={action}, '
                    f'entity_type={entity_type}, entity_id={entity_id}'
                )
                
            except Exception as e:
                # 记录日志失败不影响主流程
                from app.extensions import db
                db.session.rollback()
                current_app.logger.error(f'记录操作日志失败：{str(e)}', exc_info=True)
            
            return response
        
        return wrapper
    return decorator
