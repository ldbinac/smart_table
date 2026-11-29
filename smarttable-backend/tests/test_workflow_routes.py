"""
工作流相关 API 路由集成测试
测试 workflows、approvals、webhooks、workflow_templates 端点。
"""
import pytest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from app.extensions import db
from app.models import (
    User,
    Base,
    BaseMember,
    MemberRole,
    Table,
    Field,
    Record,
    Workflow,
    WorkflowStatus,
    WorkflowInstance,
    WorkflowInstanceStatus,
    WorkflowTask,
    WorkflowTaskStatus,
    WebhookConfig,
    WebhookMethod,
)
from app.models.field import FieldType
from app.models.workflow import WorkflowNode, WorkflowNodeType, WorkflowTrigger, WorkflowVersion
from app.services.workflow_service import WorkflowService
from app.services.approval_service import ApprovalService


@pytest.fixture(scope='function')
def workflow_table(test_base):
    """在工作流测试中创建表格"""
    table = Table(base_id=test_base.id, name='测试表格', order=0)
    db.session.add(table)
    db.session.commit()
    db.session.refresh(table)
    return table


@pytest.fixture(scope='function')
def workflow_field(workflow_table):
    """在工作流测试中创建字段"""
    from app.models.field import FieldType
    field = Field(
        table_id=workflow_table.id,
        name='状态',
        type=FieldType.SINGLE_LINE_TEXT.value,
        order=0
    )
    db.session.add(field)
    db.session.commit()
    db.session.refresh(field)
    return field


@pytest.fixture(scope='function')
def viewer_member(test_base, test_viewer_user):
    """将 viewer 用户添加为 Base 的 VIEWER 成员"""
    member = BaseMember(
        base_id=test_base.id,
        user_id=test_viewer_user.id,
        role=MemberRole.VIEWER
    )
    db.session.add(member)
    db.session.commit()
    return member


@pytest.fixture(scope='function')
def editor_member(test_base, test_editor_user):
    """将 editor 用户添加为 Base 的 EDITOR 成员"""
    member = BaseMember(
        base_id=test_base.id,
        user_id=test_editor_user.id,
        role=MemberRole.EDITOR
    )
    db.session.add(member)
    db.session.commit()
    return member


@pytest.fixture(scope='function')
def created_workflow(test_base, workflow_table, test_user):
    """创建并返回一个草稿工作流"""
    workflow = WorkflowService.create_workflow(
        base_id=test_base.id,
        table_id=workflow_table.id,
        name='路由测试工作流',
        description='用于路由测试',
        created_by=test_user.id,
        trigger_config={
            'trigger_type': 'record_created',
            'filter_config': {}
        },
        nodes_config=[
            {
                'node_type': 'trigger',
                'name': '记录创建',
                'config': {},
                'order': 0,
                'next_nodes': []
            }
        ]
    )
    return workflow


class TestWorkflowRoutes:
    """测试工作流路由"""

    def test_get_workflows_list(self, client, auth_headers, test_base, created_workflow):
        """测试获取 Base 下工作流列表"""
        response = client.get(
            f'/api/bases/{test_base.id}/workflows',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert len(data['data']) >= 1

    def test_create_workflow(self, client, auth_headers, test_base, workflow_table):
        """测试创建工作流"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '新建工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_created',
                    'filter_config': {}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'order': 0
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert data['data']['name'] == '新建工作流'

    def test_create_workflow_requires_table_id(self, client, auth_headers, test_base):
        """测试创建工作流时必须提供 table_id"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={'name': '无表工作流'},
            headers=auth_headers
        )
        assert response.status_code == 400
        data = response.get_json()
        assert data['success'] is False
        assert '请选择关联数据表' in data['message']

    def test_update_nodes_returns_action_subtype_as_node_type(
        self, client, auth_headers, created_workflow
    ):
        """测试保存 create_record/update_record/send_email/find_records 节点后，查询返回细粒度 node_type"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'create_record',
                        'name': '创建记录',
                        'config': {'target_table_id': 'table-1'},
                        'order': 1,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {},
                        'order': 2,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'send_email',
                        'name': '发送邮件',
                        'config': {},
                        'order': 3,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'find_records',
                        'name': '查找记录',
                        'config': {'target_table_id': 'table-1', 'result_variable': 'records'},
                        'order': 4,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        returned_types = {node['name']: node['node_type'] for node in data['data']}
        assert returned_types['创建记录'] == 'create_record'
        assert returned_types['更新记录'] == 'update_record'
        assert returned_types['发送邮件'] == 'send_email'
        assert returned_types['查找记录'] == 'find_records'

        # 再次 GET 确认 to_dict() 也返回细粒度类型
        get_response = client.get(
            f'/api/workflows/{created_workflow.id}/nodes',
            headers=auth_headers
        )
        assert get_response.status_code == 200
        get_data = get_response.get_json()
        returned_types = {node['name']: node['node_type'] for node in get_data['data']}
        assert returned_types['创建记录'] == 'create_record'
        assert returned_types['更新记录'] == 'update_record'
        assert returned_types['发送邮件'] == 'send_email'
        assert returned_types['查找记录'] == 'find_records'

    def test_update_nodes_preserves_uuid_ids_and_node_output_templates(
        self, client, auth_headers, created_workflow
    ):
        """保存工作流时保留合法节点 ID，确保 node_outputs 模板引用不失效（issue #83）"""
        import uuid

        webhook_id = str(uuid.uuid4())
        update_id = str(uuid.uuid4())
        template = f'{{{{node_outputs.{webhook_id}.result}}}}'

        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'id': webhook_id,
                        'node_type': 'trigger_webhook',
                        'name': 'Webhook',
                        'config': {},
                        'order': 0,
                        'next_nodes': [update_id]
                    },
                    {
                        'id': update_id,
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {
                            'updates': [{'field_id': 'field-1', 'value_template': template}]
                        },
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200

        get_response = client.get(
            f'/api/workflows/{created_workflow.id}/nodes',
            headers=auth_headers
        )
        assert get_response.status_code == 200
        nodes = get_response.get_json()['data']
        assert {node['id'] for node in nodes} == {webhook_id, update_id}

        update_node = next(node for node in nodes if node['id'] == update_id)
        assert update_node['config']['updates'][0]['value_template'] == template

    def test_update_nodes_maps_frontend_next_nodes_to_backend_ids(
        self, client, auth_headers, created_workflow
    ):
        """测试保存时把前端字符串 id 的 next_nodes 映射为后端 UUID"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'id': 'node_frontend_1',
                        'node_type': 'create_record',
                        'name': '创建记录',
                        'config': {'target_table_id': 'table-1'},
                        'order': 0,
                        'next_nodes': ['node_frontend_2']
                    },
                    {
                        'id': 'node_frontend_2',
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {},
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        nodes = data['data']
        assert len(nodes) == 2
        node_by_name = {node['name']: node for node in nodes}
        first = node_by_name['创建记录']
        second = node_by_name['更新记录']

        # 第一个节点的 next_nodes 应指向第二个节点的后端 UUID
        assert first['next_nodes'] == [second['id']]
        assert second['next_nodes'] == []

    def test_update_nodes_maps_condition_branch_targets_to_backend_ids(
        self, client, auth_headers, created_workflow
    ):
        """测试保存条件节点时把 branches 中的前端 target_node_id 映射为后端 UUID"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'id': 'node_frontend_condition',
                        'node_type': 'condition',
                        'name': '条件节点',
                        'config': {
                            'branches': [
                                {
                                    'id': 'branch_1',
                                    'name': '分支 1',
                                    'conditions': [],
                                    'conjunction': 'and',
                                    'target_node_id': 'node_frontend_a'
                                },
                                {
                                    'id': 'branch_2',
                                    'name': '分支 2',
                                    'conditions': [],
                                    'conjunction': 'and',
                                    'target_node_id': 'node_frontend_b'
                                }
                            ]
                        },
                        'order': 0,
                        'next_nodes': ['node_frontend_a', 'node_frontend_b']
                    },
                    {
                        'id': 'node_frontend_a',
                        'node_type': 'webhook',
                        'name': 'Webhook A',
                        'config': {'webhook_id': 'webhook-1'},
                        'order': 1,
                        'next_nodes': []
                    },
                    {
                        'id': 'node_frontend_b',
                        'node_type': 'webhook',
                        'name': 'Webhook B',
                        'config': {'webhook_id': 'webhook-2'},
                        'order': 2,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        nodes = data['data']
        assert len(nodes) == 3
        node_by_name = {node['name']: node for node in nodes}
        condition = node_by_name['条件节点']
        webhook_a = node_by_name['Webhook A']
        webhook_b = node_by_name['Webhook B']

        branches = condition['config']['branches']
        assert len(branches) == 2
        branch_targets = {branch['id']: branch['target_node_id'] for branch in branches}

        # branches 中的 target_node_id 应替换为后端 UUID
        assert branch_targets['branch_1'] == webhook_a['id']
        assert branch_targets['branch_2'] == webhook_b['id']

        # next_nodes 同样保持同步
        assert set(condition['next_nodes']) == {webhook_a['id'], webhook_b['id']}

    def test_update_nodes_persists_ui_layout(self, client, auth_headers, created_workflow):
        """测试 PUT /nodes 保存并返回 ui_layout"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': [],
                        'ui_layout': {'x': 120, 'y': 240}
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert len(data['data']) == 1
        assert data['data'][0]['ui_layout'] == {'x': 120, 'y': 240}

        # GET /nodes 同样返回 ui_layout
        get_response = client.get(
            f'/api/workflows/{created_workflow.id}/nodes',
            headers=auth_headers
        )
        assert get_response.status_code == 200
        get_data = get_response.get_json()
        assert get_data['data'][0]['ui_layout'] == {'x': 120, 'y': 240}

    def test_publish_workflow_snapshot_preserves_create_record_node_type(
        self, client, auth_headers, created_workflow
    ):
        """测试发布后版本快照保留 create_record 细粒度类型与完整配置"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'create_record',
                        'name': '创建记录',
                        'config': {
                            'target_table_id': 'table-1',
                            'field_mappings': [
                                {
                                    'target_field_id': 'target-1',
                                    'source_field_id': 'source-1',
                                    'value_template': '{{trigger.record.source-1}}'
                                }
                            ]
                        },
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200

        publish_response = client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 200

        versions_response = client.get(
            f'/api/workflows/{created_workflow.id}/versions',
            headers=auth_headers
        )
        assert versions_response.status_code == 200
        versions_data = versions_response.get_json()
        assert versions_data['success'] is True
        assert len(versions_data['data']) == 1

        snapshot = versions_data['data'][0]['config_snapshot']
        nodes = snapshot['nodes']
        assert len(nodes) == 2
        create_node = [n for n in nodes if n['name'] == '创建记录'][0]
        assert create_node['node_type'] == 'create_record'
        assert create_node['config']['target_table_id'] == 'table-1'
        assert create_node['config']['field_mappings'][0]['target_field_id'] == 'target-1'
        assert create_node['config']['field_mappings'][0]['value_template'] == '{{trigger.record.source-1}}'

    def test_version_snapshot_with_legacy_action_subtype_can_be_loaded(
        self, client, auth_headers, created_workflow, test_user
    ):
        """测试历史版本快照中以 action + action_type 存储的节点可被正确识别"""
        # 直接写入一个旧格式版本快照
        version = WorkflowVersion(
            workflow_id=created_workflow.id,
            version_number=created_workflow.current_version + 1,
            config_snapshot={
                'name': created_workflow.name,
                'nodes': [
                    {
                        'id': 'legacy-node-1',
                        'workflow_id': str(created_workflow.id),
                        'node_type': 'action',
                        'name': '旧版创建记录',
                        'config': {
                            'action_type': 'create_record',
                            'target_table_id': 'legacy-table',
                            'field_mappings': []
                        },
                        'order': 0,
                        'next_nodes': []
                    }
                ],
                'triggers': []
            },
            created_by=test_user.id
        )
        db.session.add(version)
        created_workflow.current_version += 1
        db.session.commit()

        versions_response = client.get(
            f'/api/workflows/{created_workflow.id}/versions',
            headers=auth_headers
        )
        assert versions_response.status_code == 200
        versions_data = versions_response.get_json()
        snapshot = versions_data['data'][0]['config_snapshot']
        legacy_node = [n for n in snapshot['nodes'] if n['name'] == '旧版创建记录'][0]
        # 后端快照直接返回原始数据，不经过 to_dict()，因此仍为 action；
        # 前端 getVersionNodes 会使用 normalizeWorkflowNodes 处理，这里仅校验快照完整保留
        assert legacy_node['node_type'] == 'action'
        assert legacy_node['config']['action_type'] == 'create_record'
        assert legacy_node['config']['target_table_id'] == 'legacy-table'

    def test_viewer_cannot_create_workflow(
        self, client, viewer_auth_headers, test_base, workflow_table, viewer_member
    ):
        """测试 VIEWER 无法通过 API 创建工作流"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': 'viewer 创建',
                'table_id': str(workflow_table.id)
            },
            headers=viewer_auth_headers
        )
        assert response.status_code == 403

    def test_update_workflow(self, client, auth_headers, created_workflow):
        """测试更新草稿工作流"""
        response = client.put(
            f'/api/workflows/{created_workflow.id}',
            json={'name': '已更新名称'},
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['name'] == '已更新名称'

    def test_update_workflow_name_and_description_in_any_status(
        self, client, auth_headers, created_workflow
    ):
        """测试已发布状态下仍可编辑名称和描述"""
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        response = client.put(
            f'/api/workflows/{created_workflow.id}',
            json={'name': '已发布新名称', 'description': '已发布新描述'},
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['name'] == '已发布新名称'
        assert data['data']['description'] == '已发布新描述'

    def test_update_workflow_table_id_rejected_when_active(
        self, client, auth_headers, created_workflow, workflow_table
    ):
        """测试已发布状态下变更关联数据表返回 400"""
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        response = client.put(
            f'/api/workflows/{created_workflow.id}',
            json={'table_id': str(workflow_table.id)},
            headers=auth_headers
        )
        assert response.status_code == 400

    def test_publish_workflow(self, client, auth_headers, created_workflow):
        """测试发布工作流"""
        response = client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['workflow']['status'] == 'active'

    def test_pause_and_resume_workflow(self, client, auth_headers, created_workflow):
        """测试暂停与恢复工作流"""
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        response = client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )
        assert response.status_code == 200
        assert response.get_json()['data']['workflow']['status'] == 'paused'

        response = client.post(
            f'/api/workflows/{created_workflow.id}/resume',
            headers=auth_headers
        )
        assert response.status_code == 200
        assert response.get_json()['data']['workflow']['status'] == 'active'

    def test_delete_workflow(self, client, auth_headers, created_workflow):
        """测试删除工作流"""
        response = client.delete(
            f'/api/workflows/{created_workflow.id}',
            headers=auth_headers
        )
        assert response.status_code == 200

        get_response = client.get(
            f'/api/workflows/{created_workflow.id}',
            headers=auth_headers
        )
        assert get_response.status_code == 404

    def test_get_workflow_instances(self, client, auth_headers, created_workflow):
        """测试获取工作流实例列表"""
        WorkflowService.publish_workflow(created_workflow.id, created_by=created_workflow.created_by)
        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.RUNNING
        )
        db.session.add(instance)
        db.session.commit()

        response = client.get(
            f'/api/workflows/{created_workflow.id}/instances',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert data['meta']['pagination']['total'] == 1

    def test_get_workflow_instance_returns_node_name_in_logs(
        self, client, auth_headers, created_workflow
    ):
        """测试实例详情接口的 execution_logs 包含 node_name 字段"""
        from app.models.workflow_instance import WorkflowExecutionLog

        # 添加一个动作节点，使其有名称
        node = WorkflowNode(
            workflow_id=created_workflow.id,
            node_type=WorkflowNodeType.ACTION,
            name='通知用户',
            config={'action_type': 'send_email'},
            order=1
        )
        db.session.add(node)
        db.session.commit()

        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.COMPLETED
        )
        db.session.add(instance)
        db.session.commit()

        # 关联节点的日志
        log_with_node = WorkflowExecutionLog(
            instance_id=instance.id,
            node_id=node.id,
            node_type='action',
            status='completed',
            input_context={},
            output_result={}
        )
        # node_id 为空的日志（如系统触发器）
        log_without_node = WorkflowExecutionLog(
            instance_id=instance.id,
            node_id=None,
            node_type='trigger',
            status='completed',
            input_context={},
            output_result={}
        )
        db.session.add_all([log_with_node, log_without_node])
        db.session.commit()

        response = client.get(
            f'/api/workflows/{created_workflow.id}/instances/{instance.id}',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        logs = data['data']['execution_logs']
        assert len(logs) == 2

        log_by_type = {log['node_type']: log for log in logs}
        # 关联节点时返回节点名称
        assert log_by_type['action']['node_name'] == '通知用户'
        # node_id 为空时 node_name 为 None
        assert log_by_type['trigger']['node_name'] is None

    def test_get_workflow_instance_node_name_null_when_node_deleted(
        self, client, auth_headers, created_workflow
    ):
        """测试节点被删除后（外键 SET NULL），execution_log 的 node_name 返回 None"""
        from app.models.workflow_instance import WorkflowExecutionLog

        node = WorkflowNode(
            workflow_id=created_workflow.id,
            node_type=WorkflowNodeType.ACTION,
            name='待删除节点',
            config={'action_type': 'update_record'},
            order=1
        )
        db.session.add(node)
        db.session.commit()

        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.COMPLETED
        )
        db.session.add(instance)
        db.session.commit()

        log = WorkflowExecutionLog(
            instance_id=instance.id,
            node_id=node.id,
            node_type='action',
            status='completed',
            input_context={},
            output_result={}
        )
        db.session.add(log)
        db.session.commit()

        # 删除节点，外键 ondelete='SET NULL' 使 log.node_id 变为 NULL
        db.session.delete(node)
        db.session.commit()

        response = client.get(
            f'/api/workflows/{created_workflow.id}/instances/{instance.id}',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        logs = data['data']['execution_logs']
        assert len(logs) == 1
        assert logs[0]['node_name'] is None

    def test_edit_nodes_when_paused(self, client, auth_headers, created_workflow):
        """测试暂停状态下可以编辑节点"""
        # 先发布
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        # 暂停
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 暂停状态下编辑节点
        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {
                            'action_type': 'update_record',
                            'updates': []
                        },
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert len(data['data']) == 2

    def test_edit_trigger_when_paused(self, client, auth_headers, created_workflow):
        """测试暂停状态下可以编辑触发器"""
        # 先发布
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        # 暂停
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 暂停状态下编辑触发器
        response = client.put(
            f'/api/workflows/{created_workflow.id}/trigger',
            json={
                'trigger_type': 'record_updated',
                'filter_config': {}
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

    def test_cannot_edit_nodes_when_active(self, client, auth_headers, created_workflow):
        """测试已发布(active)状态不能编辑节点"""
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        response = client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 400
        data = response.get_json()
        assert '暂停' in data.get('message', '') or '草稿' in data.get('message', '')

    def test_publish_from_paused_state(self, client, auth_headers, created_workflow):
        """测试从暂停状态发布工作流"""
        # 先发布
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert created_workflow.current_version == 1

        # 暂停
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 编辑节点
        client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )

        # 再次发布
        response = client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['workflow']['status'] == 'active'
        # 版本号递增
        assert data['data']['workflow']['current_version'] == 2

    def test_publish_allows_missing_trigger(self, client, auth_headers, test_base, workflow_table):
        """测试发布时允许缺少触发器"""
        # 创建无触发器的工作流
        workflow = WorkflowService.create_workflow(
            base_id=test_base.id,
            table_id=workflow_table.id,
            name='无触发器工作流',
            created_by=test_base.owner_id,
            trigger_config=None,
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )
        # 手动删除触发器
        WorkflowTrigger.query.filter_by(workflow_id=workflow.id).delete()
        db.session.commit()

        response = client.post(
            f'/api/workflows/{workflow.id}/publish',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['workflow']['status'] == 'active'

    def test_publish_allows_missing_nodes(self, client, auth_headers, test_base, workflow_table):
        """测试发布时允许缺少节点"""
        workflow = WorkflowService.create_workflow(
            base_id=test_base.id,
            table_id=workflow_table.id,
            name='无节点工作流',
            created_by=test_base.owner_id,
            trigger_config={'trigger_type': 'record_created', 'filter_config': {}},
            nodes_config=None
        )
        # 手动删除节点
        WorkflowNode.query.filter_by(workflow_id=workflow.id).delete()
        db.session.commit()

        response = client.post(
            f'/api/workflows/{workflow.id}/publish',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['data']['workflow']['status'] == 'active'

    def test_snapshot_creates_version_when_paused_with_changes(self, client, auth_headers, created_workflow):
        """测试暂停状态修改后保存快照会创建新版本"""
        # 先发布（v1）
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert created_workflow.current_version == 1

        # 暂停
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 修改节点
        client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {
                            'action_type': 'update_record',
                            'updates': []
                        },
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )

        # 保存快照
        response = client.post(
            f'/api/workflows/{created_workflow.id}/snapshot',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert data['data']['version_number'] == 2

    def test_snapshot_skips_when_no_changes(self, client, auth_headers, created_workflow):
        """测试暂停状态无变更时保存快照不会创建新版本"""
        # 先发布（v1）
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        # 暂停（未做任何修改）
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 保存快照（应无变更）
        response = client.post(
            f'/api/workflows/{created_workflow.id}/snapshot',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True
        assert data['data'] is None  # 无变更时返回 None
        # 版本号不变
        db.session.refresh(created_workflow)
        assert created_workflow.current_version == 1

    def test_snapshot_rejected_for_draft(self, client, auth_headers, created_workflow):
        """测试草稿状态不允许保存版本快照"""
        response = client.post(
            f'/api/workflows/{created_workflow.id}/snapshot',
            headers=auth_headers
        )
        assert response.status_code == 400

    def test_snapshot_rejected_for_active(self, client, auth_headers, created_workflow):
        """测试已发布状态不允许保存版本快照"""
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        response = client.post(
            f'/api/workflows/{created_workflow.id}/snapshot',
            headers=auth_headers
        )
        assert response.status_code == 400

    def test_snapshot_then_publish_version_consistency(self, client, auth_headers, created_workflow):
        """测试暂停状态保存快照后再发布，版本号连续递增"""
        # 先发布（v1）
        client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )

        # 暂停
        client.post(
            f'/api/workflows/{created_workflow.id}/pause',
            headers=auth_headers
        )

        # 修改节点（增加新节点，产生实质变更）并保存快照（v2）
        client.put(
            f'/api/workflows/{created_workflow.id}/nodes',
            json={
                'nodes': [
                    {
                        'node_type': 'trigger',
                        'name': '记录创建',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    },
                    {
                        'node_type': 'update_record',
                        'name': '更新记录',
                        'config': {
                            'action_type': 'update_record',
                            'updates': []
                        },
                        'order': 1,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        snapshot_response = client.post(
            f'/api/workflows/{created_workflow.id}/snapshot',
            headers=auth_headers
        )
        assert snapshot_response.get_json()['data']['version_number'] == 2

        # 再发布（v3）
        publish_response = client.post(
            f'/api/workflows/{created_workflow.id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 200
        publish_data = publish_response.get_json()
        assert publish_data['data']['workflow']['current_version'] == 3
        assert publish_data['data']['workflow']['status'] == 'active'


class TestSpecifiedTimeWorkflowRoutes:
    """测试 specified_time 触发器工作流路由"""

    def _future_schedule(self, repeat_type='no_repeat'):
        """构造一个未来的合法定时配置"""
        future = datetime.now(timezone.utc) + timedelta(days=1)
        schedule = {
            'start_date': future.strftime('%Y-%m-%d'),
            'start_time': future.strftime('%H:%M'),
            'repeat_type': repeat_type,
            'end_type': 'never',
        }
        if repeat_type == 'custom':
            schedule['custom_interval'] = 1
            schedule['custom_unit'] = 'day'
        return schedule

    def test_create_workflow_with_specified_time_trigger(
        self, client, auth_headers, test_base, workflow_table
    ):
        """通过 API 创建 specified_time 触发器工作流"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '定时触发工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'specified_time',
                    'filter_config': {'schedule': self._future_schedule()}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '定时触发',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert data['data']['name'] == '定时触发工作流'

        trigger_response = client.get(
            f"/api/workflows/{data['data']['id']}/trigger",
            headers=auth_headers
        )
        assert trigger_response.status_code == 200
        trigger_data = trigger_response.get_json()
        assert trigger_data['data']['trigger_type'] == 'specified_time'
        assert trigger_data['data']['filter_config']['schedule'] is not None

    def test_update_workflow_specified_time_trigger(
        self, client, auth_headers, test_base, workflow_table
    ):
        """通过 PUT 更新触发器为 specified_time 并附带 schedule"""
        create_response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '待更新定时工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_created',
                    'filter_config': {}
                }
            },
            headers=auth_headers
        )
        assert create_response.status_code == 201
        workflow_id = create_response.get_json()['data']['id']

        schedule = self._future_schedule(repeat_type='weekly')
        response = client.put(
            f'/api/workflows/{workflow_id}',
            json={
                'trigger_config': {
                    'trigger_type': 'specified_time',
                    'filter_config': {'schedule': schedule}
                }
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        trigger_response = client.get(
            f'/api/workflows/{workflow_id}/trigger',
            headers=auth_headers
        )
        assert trigger_response.status_code == 200
        trigger_data = trigger_response.get_json()
        assert trigger_data['data']['trigger_type'] == 'specified_time'
        assert trigger_data['data']['filter_config']['schedule'] == schedule

    def test_publish_specified_time_workflow(
        self, client, auth_headers, test_base, workflow_table
    ):
        """发布 specified_time 工作流后状态变为 active"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '待发布定时工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'specified_time',
                    'filter_config': {'schedule': self._future_schedule()}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '定时触发',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        workflow_id = response.get_json()['data']['id']

        publish_response = client.post(
            f'/api/workflows/{workflow_id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 200
        publish_data = publish_response.get_json()
        assert publish_data['data']['workflow']['status'] == 'active'

    def test_publish_specified_time_requires_schedule(
        self, client, auth_headers, test_base, workflow_table
    ):
        """specified_time 触发器缺少 schedule 时发布应返回 400"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '缺少 schedule 的定时工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'specified_time',
                    'filter_config': {}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '定时触发',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        workflow_id = response.get_json()['data']['id']

        publish_response = client.post(
            f'/api/workflows/{workflow_id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 400
        data = publish_response.get_json()
        assert 'schedule' in data.get('message', '').lower() or 'schedule' in data.get('message', '')


class TestRecordTimeReachedWorkflowRoutes:
    """测试 record_time_reached 触发器工作流路由"""

    def test_create_workflow_with_record_time_reached_trigger(
        self, client, auth_headers, test_base, workflow_table
    ):
        """通过 API 创建 record_time_reached 触发器工作流"""
        from app.models.field import FieldType

        date_time_field = Field(
            table_id=workflow_table.id,
            name='截止时间',
            type=FieldType.DATE_TIME.value,
            order=1,
        )
        db.session.add(date_time_field)
        db.session.commit()

        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '到达记录时间工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_time_reached',
                    'filter_config': {'time_field_id': str(date_time_field.id)}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '到达记录时间',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert data['data']['name'] == '到达记录时间工作流'

        trigger_response = client.get(
            f"/api/workflows/{data['data']['id']}/trigger",
            headers=auth_headers
        )
        assert trigger_response.status_code == 200
        trigger_data = trigger_response.get_json()
        assert trigger_data['data']['trigger_type'] == 'record_time_reached'
        assert trigger_data['data']['filter_config']['time_field_id'] == str(date_time_field.id)

    def test_update_workflow_record_time_reached_trigger(
        self, client, auth_headers, test_base, workflow_table
    ):
        """通过 PUT 更新触发器为 record_time_reached"""
        from app.models.field import FieldType

        date_field = Field(
            table_id=workflow_table.id,
            name='截止日期',
            type=FieldType.DATE.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        create_response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '待更新到达时间工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_created',
                    'filter_config': {}
                }
            },
            headers=auth_headers
        )
        assert create_response.status_code == 201
        workflow_id = create_response.get_json()['data']['id']

        response = client.put(
            f'/api/workflows/{workflow_id}',
            json={
                'trigger_config': {
                    'trigger_type': 'record_time_reached',
                    'filter_config': {'time_field_id': str(date_field.id)}
                }
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        trigger_response = client.get(
            f'/api/workflows/{workflow_id}/trigger',
            headers=auth_headers
        )
        assert trigger_response.status_code == 200
        trigger_data = trigger_response.get_json()
        assert trigger_data['data']['trigger_type'] == 'record_time_reached'
        assert trigger_data['data']['filter_config']['time_field_id'] == str(date_field.id)

    def test_publish_record_time_reached_workflow(
        self, client, auth_headers, test_base, workflow_table
    ):
        """发布 record_time_reached 工作流后状态变为 active"""
        from app.models.field import FieldType

        date_time_field = Field(
            table_id=workflow_table.id,
            name='截止时间',
            type=FieldType.DATE_TIME.value,
            order=1,
        )
        db.session.add(date_time_field)
        db.session.commit()

        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '待发布到达时间工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_time_reached',
                    'filter_config': {'time_field_id': str(date_time_field.id)}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '到达记录时间',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        workflow_id = response.get_json()['data']['id']

        publish_response = client.post(
            f'/api/workflows/{workflow_id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 200
        publish_data = publish_response.get_json()
        assert publish_data['data']['workflow']['status'] == 'active'

    def test_publish_record_time_reached_requires_time_field_id(
        self, client, auth_headers, test_base, workflow_table
    ):
        """record_time_reached 触发器缺少 time_field_id 时发布应返回 400"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '缺少时间字段的到达时间工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_time_reached',
                    'filter_config': {}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '到达记录时间',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        workflow_id = response.get_json()['data']['id']

        publish_response = client.post(
            f'/api/workflows/{workflow_id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 400
        data = publish_response.get_json()
        assert '时间字段' in data.get('message', '') or 'time_field' in data.get('message', '').lower()

    def test_publish_record_time_reached_requires_date_type_field(
        self, client, auth_headers, test_base, workflow_table, workflow_field
    ):
        """record_time_reached 触发器指向非日期字段时发布应返回 400"""
        response = client.post(
            f'/api/bases/{test_base.id}/workflows',
            json={
                'name': '非日期字段的到达时间工作流',
                'table_id': str(workflow_table.id),
                'trigger_config': {
                    'trigger_type': 'record_time_reached',
                    'filter_config': {'time_field_id': str(workflow_field.id)}
                },
                'nodes_config': [
                    {
                        'node_type': 'trigger',
                        'name': '到达记录时间',
                        'config': {},
                        'order': 0,
                        'next_nodes': []
                    }
                ]
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        workflow_id = response.get_json()['data']['id']

        publish_response = client.post(
            f'/api/workflows/{workflow_id}/publish',
            headers=auth_headers
        )
        assert publish_response.status_code == 400

    def test_update_trigger_to_record_time_reached(
        self, client, auth_headers, created_workflow, workflow_table
    ):
        """通过 PUT /trigger 更新触发器为 record_time_reached"""
        from app.models.field import FieldType

        date_field = Field(
            table_id=workflow_table.id,
            name='截止日期',
            type=FieldType.DATE.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        response = client.put(
            f'/api/workflows/{created_workflow.id}/trigger',
            json={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_field.id)}
            },
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

        trigger_response = client.get(
            f'/api/workflows/{created_workflow.id}/trigger',
            headers=auth_headers
        )
        assert trigger_response.status_code == 200
        trigger_data = trigger_response.get_json()
        assert trigger_data['data']['trigger_type'] == 'record_time_reached'
        assert trigger_data['data']['filter_config']['time_field_id'] == str(date_field.id)


class TestApprovalRoutes:
    """测试审批路由"""

    def test_get_approvals_list(self, client, auth_headers, test_base, created_workflow, workflow_field):
        """测试获取我的审批列表"""
        WorkflowService.publish_workflow(created_workflow.id, created_by=created_workflow.created_by)
        record = Record(
            table_id=created_workflow.table_id,
            values={str(workflow_field.id): '测试'},
            created_by=created_workflow.created_by
        )
        db.session.add(record)
        db.session.commit()

        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.RUNNING,
            trigger_record_id=record.id
        )
        db.session.add(instance)
        db.session.commit()

        # 创建审批节点和任务
        node = WorkflowNode(
            workflow_id=created_workflow.id,
            node_type='approval',
            name='审批',
            config={
                'mode': 'any',
                'approvers': {
                    'source': 'fixed_users',
                    'user_ids': [str(created_workflow.created_by)]
                }
            },
            order=1
        )
        db.session.add(node)
        db.session.commit()

        task = WorkflowTask(
            instance_id=instance.id,
            node_id=node.id,
            assignee_id=created_workflow.created_by,
            status=WorkflowTaskStatus.PENDING
        )
        db.session.add(task)
        db.session.commit()

        response = client.get(
            f'/api/bases/{test_base.id}/approvals?status=pending',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert isinstance(data, dict)
        assert data['success'] is True

    def test_approve_task(self, client, auth_headers, test_base, created_workflow, workflow_field):
        """测试通过 API 同意审批"""
        WorkflowService.publish_workflow(created_workflow.id, created_by=created_workflow.created_by)
        record = Record(
            table_id=created_workflow.table_id,
            values={str(workflow_field.id): '测试'},
            created_by=created_workflow.created_by
        )
        db.session.add(record)
        db.session.commit()

        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.RUNNING,
            trigger_record_id=record.id
        )
        db.session.add(instance)
        db.session.commit()

        node = WorkflowNode(
            workflow_id=created_workflow.id,
            node_type='approval',
            name='审批',
            config={
                'mode': 'any',
                'approvers': {
                    'source': 'fixed_users',
                    'user_ids': [str(created_workflow.created_by)]
                }
            },
            order=1
        )
        db.session.add(node)
        db.session.commit()

        with patch.object(ApprovalService, '_send_notification'):
            with patch.object(ApprovalService, '_emit_if_enabled'):
                task = WorkflowTask(
                    instance_id=instance.id,
                    node_id=node.id,
                    assignee_id=created_workflow.created_by,
                    status=WorkflowTaskStatus.PENDING
                )
                db.session.add(task)
                db.session.commit()

                response = client.post(
                    f'/api/approvals/{task.id}/approve',
                    json={'comment': '同意'},
                    headers=auth_headers
                )
                assert response.status_code == 200
                data = response.get_json()
                assert data['success'] is True

    def test_non_assignee_cannot_approve(
        self, client, editor_auth_headers, test_base, created_workflow,
        workflow_field, editor_member, test_user
    ):
        """测试非审批人无法通过 API 同意"""
        WorkflowService.publish_workflow(created_workflow.id, created_by=test_user.id)
        record = Record(
            table_id=created_workflow.table_id,
            values={str(workflow_field.id): '测试'},
            created_by=test_user.id
        )
        db.session.add(record)
        db.session.commit()

        instance = WorkflowInstance(
            workflow_id=created_workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.RUNNING,
            trigger_record_id=record.id
        )
        db.session.add(instance)
        db.session.commit()

        node = WorkflowNode(
            workflow_id=created_workflow.id,
            node_type='approval',
            name='审批',
            config={
                'mode': 'any',
                'approvers': {
                    'source': 'fixed_users',
                    'user_ids': [str(test_user.id)]
                }
            },
            order=1
        )
        db.session.add(node)
        db.session.commit()

        task = WorkflowTask(
            instance_id=instance.id,
            node_id=node.id,
            assignee_id=test_user.id,
            status=WorkflowTaskStatus.PENDING
        )
        db.session.add(task)
        db.session.commit()

        response = client.post(
            f'/api/approvals/{task.id}/approve',
            headers=editor_auth_headers
        )
        assert response.status_code == 403


class TestWebhookRoutes:
    """测试 Webhook 路由"""

    def test_create_webhook(self, client, auth_headers, test_base):
        """测试创建 Webhook"""
        response = client.post(
            f'/api/bases/{test_base.id}/webhooks',
            json={
                'name': '测试 Webhook',
                'url': 'https://example.com/webhook',
                'method': 'POST',
                'headers': {'X-Custom': 'value'}
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert data['data']['name'] == '测试 Webhook'

    def test_viewer_cannot_create_webhook(
        self, client, viewer_auth_headers, test_base, viewer_member
    ):
        """测试 VIEWER 无法创建 Webhook"""
        response = client.post(
            f'/api/bases/{test_base.id}/webhooks',
            json={
                'name': 'viewer webhook',
                'url': 'https://example.com/webhook'
            },
            headers=viewer_auth_headers
        )
        assert response.status_code == 403

    def test_get_webhooks_list(self, client, auth_headers, test_base, test_user):
        """测试获取 Webhook 列表"""
        webhook = WebhookConfig(
            base_id=test_base.id,
            name='列表 Webhook',
            url='https://example.com/list',
            method=WebhookMethod.POST,
            created_by=test_user.id
        )
        db.session.add(webhook)
        db.session.commit()

        response = client.get(
            f'/api/bases/{test_base.id}/webhooks',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert len(data['data']) >= 1


class TestWorkflowTemplateRoutes:
    """测试工作流模板路由"""

    def test_list_templates(self, client, auth_headers):
        """测试获取模板列表"""
        response = client.get(
            '/api/workflow-templates',
            headers=auth_headers
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['success'] is True

    def test_save_as_template(self, client, auth_headers, created_workflow):
        """测试将工作流保存为模板"""
        response = client.post(
            '/api/workflow-templates',
            json={
                'workflow_id': str(created_workflow.id),
                'name': '我的模板',
                'category': 'test'
            },
            headers=auth_headers
        )
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert 'template_id' in data['data']
