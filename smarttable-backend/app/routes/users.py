"""
用户管理路由模块
提供用户搜索、查询等接口
"""
from flask import Blueprint, request, g
from sqlalchemy import or_, func

from app.extensions import db
from app.models.user import User, UserStatus
from app.utils.datetime_utils import serialize_datetime
from app.utils.decorators import jwt_required
from app.utils.response import success_response, error_response

users_bp = Blueprint('users', __name__)


@users_bp.route('/users/search', methods=['GET'])
@jwt_required
def search_users():
    """
    搜索用户
    ---
    tags:
      - Users
    security:
      - Bearer: []
    description: 根据关键词搜索用户（匹配用户名或邮箱）
    parameters:
      - name: query
        in: query
        type: string
        description: 搜索关键词（匹配用户名或邮箱）
      - name: base_id
        in: query
        type: string
        description: 可选，限制在指定基础的成员中搜索
      - name: page
        in: query
        type: integer
        default: 1
        description: 页码
      - name: per_page
        in: query
        type: integer
        default: 20
        description: 每页数量，最大 100
    responses:
      200:
        description: 返回用户列表及总数
      401:
        description: 未授权访问
    """
    # 获取查询参数
    query = request.args.get('query', '').strip()
    base_id = request.args.get('base_id')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    
    # 限制每页数量
    if per_page > 100:
        per_page = 100
    if per_page < 1:
        per_page = 20
    if page < 1:
        page = 1
    
    # 构建查询
    user_query = db.session.query(User).filter(User.status == UserStatus.ACTIVE)
    
    # 如果指定了 base_id，只搜索该基础的成员
    if base_id:
        from app.models.base import BaseMember
        user_query = user_query.join(
            BaseMember, 
            BaseMember.user_id == User.id
        ).filter(BaseMember.base_id == base_id)
    
    # 如果有搜索关键词，按名称、邮箱或用户名搜索
    if query:
        from app.utils.validators import escape_like_pattern
        escaped = escape_like_pattern(query)
        search_pattern = f'%{escaped}%'
        user_query = user_query.filter(
            or_(
                func.lower(User.name).like(func.lower(search_pattern), escape="\\"),
                func.lower(User.email).like(func.lower(search_pattern), escape="\\"),
                func.lower(User.username).like(func.lower(search_pattern), escape="\\")
            )
        )
    
    # 排序：优先显示最近登录的用户
    user_query = user_query.order_by(User.last_login_at.desc().nullslast())
    
    # 分页
    pagination = user_query.paginate(page=page, per_page=per_page, error_out=False)
    users = pagination.items
    
    # 构建响应数据
    users_data = [{
        'id': str(user.id),
        'name': user.name,
        'username': user.username,
        'email': user.email,
        'avatar': user.avatar,
        'role': user.role.value if user.role else None,
        'status': user.status.value if user.status else None,
    } for user in users]
    
    return success_response({
        'users': users_data,
        'total': pagination.total,
        'page': page,
        'per_page': per_page,
        'total_pages': pagination.pages
    })


@users_bp.route('/users/<user_id>', methods=['GET'])
@jwt_required
def get_user(user_id):
    """
    根据ID获取用户信息
    ---
    tags:
      - Users
    security:
      - Bearer: []
    description: 根据用户 ID 获取用户详细信息
    parameters:
      - name: user_id
        in: path
        type: string
        required: true
        description: 用户 ID
    responses:
      200:
        description: 返回用户详细信息
      401:
        description: 未授权访问
      404:
        description: 用户不存在
    """
    user = db.session.get(User, user_id)
    
    if not user:
        return error_response(message='user_does_not_exist', code=404)
    
    return success_response({
        'id': str(user.id),
        'name': user.name,
        'username': user.username,
        'email': user.email,
        'avatar': user.avatar,
        'role': user.role.value if user.role else None,
        'status': user.status.value if user.status else None,
        'email_verified': user.email_verified,
        'last_login_at': serialize_datetime(user.last_login_at),
        'created_at': serialize_datetime(user.created_at),
    })


@users_bp.route('/users/batch', methods=['POST'])
@jwt_required
def get_users_batch():
    """
    批量获取用户信息
    ---
    tags:
      - Users
    security:
      - Bearer: []
    description: 通过用户 ID 列表批量获取用户信息
    parameters:
      - name: body
        in: body
        schema:
          type: object
          required:
            - ids
          properties:
            ids:
              type: array
              items:
                type: string
              description: 用户 ID 列表，最多 100 个
    responses:
      200:
        description: 返回用户列表
      400:
        description: 缺少用户 ID 列表或超过数量限制
      401:
        description: 未授权访问
    """
    data = request.get_json()
    
    if not data or 'ids' not in data:
        return error_response(message='missing_user_id_list', code=400)
    
    user_ids = data['ids']
    
    if not isinstance(user_ids, list):
        return error_response(message='ids_array', code=400)
    
    # 过滤无效ID
    valid_ids = []
    for user_id in user_ids:
        str_id = str(user_id).strip()
        if str_id and str_id != '[]':
            valid_ids.append(str_id)
    
    if len(valid_ids) == 0:
        current_app.logger.debug('[Users] 无有效用户ID，返回空列表')
        return success_response([])
    
    if len(valid_ids) > 100:
        return error_response(message='search_most_users_time', code=400)
    
    # 查询用户
    users = db.session.query(User).filter(
        User.id.in_(valid_ids),
        User.status == UserStatus.ACTIVE
    ).all()
    
    users_data = [{
        'id': str(user.id),
        'name': user.name,
        'username': user.username,
        'email': user.email,
        'avatar': user.avatar,
        'role': user.role.value if user.role else None,
        'status': user.status.value if user.status else None,
    } for user in users]
    
    return success_response(users_data)


# ---------------------------------------------------------------------------
# 通知偏好（评论类）
# ---------------------------------------------------------------------------
_NOTIFICATION_PREF_KEYS = ('notify_on_mention', 'notify_on_reply', 'notify_on_record_comment')
_DEFAULT_NOTIFICATION_PREFS = {
    'notify_on_mention': True,
    'notify_on_reply': True,
    'notify_on_record_comment': True,
}


def _merged_notification_prefs(user: User) -> dict:
    prefs = dict(_DEFAULT_NOTIFICATION_PREFS)
    if user.notification_prefs:
        prefs.update({k: bool(v) for k, v in user.notification_prefs.items() if k in _NOTIFICATION_PREF_KEYS})
    return prefs


@users_bp.route('/users/me/notification-prefs', methods=['GET'])
@jwt_required
def get_my_notification_prefs():
    """获取当前用户评论类通知偏好"""
    return success_response(_merged_notification_prefs(g.current_user))


@users_bp.route('/users/me/notification-prefs', methods=['PUT'])
@jwt_required
def update_my_notification_prefs():
    """更新当前用户评论类通知偏好"""
    json_data = request.get_json(silent=True) or {}
    current = g.current_user.notification_prefs or {}
    merged = dict(_DEFAULT_NOTIFICATION_PREFS)
    merged.update({k: bool(v) for k, v in current.items() if k in _NOTIFICATION_PREF_KEYS})
    for key in _NOTIFICATION_PREF_KEYS:
        if key in json_data:
            merged[key] = bool(json_data[key])
    g.current_user.notification_prefs = merged
    db.session.commit()
    return success_response(merged, message='notification_prefs_updated')
