"""
系统级操作日志审计测试

覆盖需求：
1. Base 及内部数据表 / 文档 / 仪表盘的 CRUD 审计；
2. 插件安装、启用、停用等操作审计；
3. 系统配置更新审计；
4. 第三方应用 CRUD 审计。
"""
import json
import uuid

import pytest
from flask_jwt_extended import create_access_token

from app.extensions import db
from app.models import User, EmailTemplate, Plugin, OperationLog, ApiAppAuditLog
from app.models.user import UserRole
from app.models.plugin import PluginType, PluginStatus


@pytest.fixture(scope='function')
def admin_user(app, db_session):
    user = User(email='audit-admin@example.com', name='审计管理员')
    user.set_password('Test1234!')
    user.role = UserRole.ADMIN
    db.session.add(user)
    db.session.commit()
    db.session.refresh(user)
    return user


@pytest.fixture(scope='function')
def admin_headers(app, admin_user):
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id))
    return {'Authorization': f'Bearer {token}'}


def _logs(app, **filters):
    with app.app_context():
        query = OperationLog.query.filter_by(**filters).order_by(OperationLog.created_at.desc())
        return [
            {
                'action': row.action,
                'entity_type': row.entity_type,
                'entity_id': row.entity_id,
                'entity_key': row.entity_key,
                'status': row.status,
                'old_value': json.loads(row.old_value) if row.old_value else None,
                'new_value': json.loads(row.new_value) if row.new_value else None,
            }
            for row in query.all()
        ]


class TestBaseEntityAudit:
    def test_base_update_logs_old_and_new_values(self, client, app, auth_headers, test_base):
        original_name = test_base.name
        response = client.put(
            f'/api/bases/{test_base.id}',
            json={'name': '审计后的名称', 'description': '审计描述'},
            headers=auth_headers,
        )
        assert response.status_code == 200

        logs = _logs(app, entity_type='base', action='update')
        assert logs, '未记录 Base 更新操作日志'
        log = logs[0]
        assert log['entity_id'] == test_base.id
        assert log['old_value']['name'] == original_name
        assert log['new_value']['name'] == '审计后的名称'
        assert log['status'] == 'success'

    def test_base_create_and_delete_are_logged(self, client, app, auth_headers):
        created = client.post('/api/bases', json={'name': '审计新建'}, headers=auth_headers)
        assert created.status_code == 201
        base_id = created.get_json()['data']['id']

        create_logs = _logs(app, entity_type='base', action='create')
        assert any(log['entity_id'] == uuid.UUID(base_id) for log in create_logs)

        deleted = client.delete(f'/api/bases/{base_id}', headers=auth_headers)
        assert deleted.status_code == 200
        assert _logs(app, entity_type='base', action='delete')

    def test_table_document_dashboard_creates_are_logged(self, client, app, auth_headers, test_base):
        table = client.post(
            f'/api/bases/{test_base.id}/tables', json={'name': '审计数据表'}, headers=auth_headers
        )
        document = client.post(
            f'/api/bases/{test_base.id}/documents', json={'name': '审计文档'}, headers=auth_headers
        )
        dashboard = client.post(
            f'/api/bases/{test_base.id}/dashboards',
            json={'name': '审计仪表盘'},
            headers=auth_headers,
        )
        assert table.status_code in (200, 201)
        assert document.status_code in (200, 201)
        assert dashboard.status_code in (200, 201)

        for entity_type in ('table', 'document', 'dashboard'):
            logs = _logs(app, entity_type=entity_type, action='create')
            assert logs, f'未记录 {entity_type} 创建操作日志'
            assert logs[0]['new_value']['name'].startswith('审计')


class TestPluginAudit:
    def test_plugin_status_change_logged_with_string_key(self, client, app, admin_headers, db_session):
        plugin = Plugin(
            id='com.example.audit-plugin',
            name='审计插件',
            type=PluginType.UI,
            status=PluginStatus.INSTALLED,
            current_version='1.0.0',
            manifest={},
        )
        db.session.add(plugin)
        db.session.commit()

        response = client.put(
            f'/api/plugins/{plugin.id}/status',
            json={'status': 'enabled'},
            headers=admin_headers,
        )
        assert response.status_code == 200

        logs = _logs(app, entity_type='plugin', action='enable')
        assert logs, '未记录插件启用操作日志'
        log = logs[0]
        assert log['entity_key'] == plugin.id
        assert log['entity_id'] is None  # 非 UUID 实体标识写入 entity_key
        assert log['old_value']['status'] == PluginStatus.INSTALLED.value
        assert log['new_value']['status'] == 'enabled'

        disabled = client.put(
            f'/api/plugins/{plugin.id}/status',
            json={'status': 'disabled'},
            headers=admin_headers,
        )
        assert disabled.status_code == 200
        assert _logs(app, entity_type='plugin', action='disable')

    def test_failed_plugin_operation_is_logged(self, client, app, admin_headers):
        response = client.put(
            '/api/plugins/com.example.missing/status',
            json={'status': 'invalid'},
            headers=admin_headers,
        )
        assert response.status_code == 400
        logs = _logs(app, entity_type='plugin')
        assert any(log['status'] == 'failure' for log in logs), '失败操作未记录为 failure'


class TestSystemConfigAudit:
    def test_email_template_update_logged(self, client, app, admin_headers, db_session):
        template = EmailTemplate(
            template_key='audit_template',
            name='审计模板',
            subject='旧主题',
            content_html='<p>旧内容</p>',
            content_text='旧内容',
        )
        db.session.add(template)
        db.session.commit()

        response = client.put(
            '/api/admin/email/templates/audit_template',
            json={'subject': '新主题'},
            headers=admin_headers,
        )
        assert response.status_code == 200

        logs = _logs(app, entity_type='email_template', action='update')
        assert logs, '未记录邮件模板更新操作日志'
        assert logs[0]['entity_key'] == 'audit_template'
        assert logs[0]['old_value']['subject'] == '旧主题'
        assert logs[0]['new_value']['subject'] == '新主题'


class TestNoDuplicateAudit:
    def test_document_versions_not_in_global_log(self, client, app, auth_headers, test_base):
        created = client.post(
            f'/api/bases/{test_base.id}/documents',
            json={'name': '版本测试文档', 'content': '正文内容'},
            headers=auth_headers,
        )
        assert created.status_code in (200, 201)
        doc_id = created.get_json()['data']['id']

        # 正文修改（名称不变）不写入全局日志
        content_update = client.put(
            f'/api/documents/{doc_id}',
            json={'content': '新的正文内容'},
            headers=auth_headers,
        )
        assert content_update.status_code == 200
        assert not _logs(app, entity_type='document', action='update')

        # 版本创建 / 恢复 / 删除由 document_versions 表记录，不写入全局日志
        assert client.post(f'/api/documents/{doc_id}/versions', json={'name': 'v1'}, headers=auth_headers).status_code in (200, 201)
        assert not _logs(app, entity_type='document_version')

        # 仅名称修改写入一条摘要日志，且不包含正文
        renamed = client.put(
            f'/api/documents/{doc_id}',
            json={'name': '重命名文档', 'content': '更多正文内容'},
            headers=auth_headers,
        )
        assert renamed.status_code == 200
        logs = _logs(app, entity_type='document', action='update')
        assert len(logs) == 1
        assert logs[0]['new_value']['name'] == '重命名文档'
        assert 'content' not in json.dumps(logs[0]['old_value'])
        assert 'content' not in json.dumps(logs[0]['new_value'])

        assert client.delete(f'/api/documents/{doc_id}', headers=auth_headers).status_code == 200
        assert _logs(app, entity_type='document', action='delete')

    def test_record_changes_not_in_global_log(self, client, app, auth_headers, test_table, test_field):
        created = client.post(
            f'/api/tables/{test_table.id}/records',
            json={'values': {str(test_field.id): '测试数据'}},
            headers=auth_headers,
        )
        assert created.status_code in (200, 201)
        assert not _logs(app, entity_type='record')

    def test_oauth_app_uses_dedicated_audit_log(self, client, app, admin_headers, db_session, test_base):
        created = client.post(
            '/api/oauth/apps',
            headers=admin_headers,
            json={
                'app_name': '审计第三方应用',
                'allowed_bases': [str(test_base.id)],
                'scopes': 'base:read record:read',
            },
        )
        assert created.status_code == 201
        app_id = created.get_json()['data']['id']

        assert not _logs(app, entity_type='oauth_app'), '第三方应用不应重复写入全局操作日志'
        with app.app_context():
            audit_actions = [row.action for row in ApiAppAuditLog.query.filter_by(app_id=uuid.UUID(app_id)).all()]
        assert 'app_create' in audit_actions

        updated = client.put(
            f'/api/oauth/apps/{app_id}',
            headers=admin_headers,
            json={'app_name': '重命名后的第三方应用'},
        )
        assert updated.status_code == 200
        assert not _logs(app, entity_type='oauth_app')
