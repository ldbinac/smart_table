"""
WorkflowService 单元测试
测试工作流 CRUD、状态管理与触发匹配能力。
"""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app import create_app
from app.extensions import db
from app.models import (
    User,
    Base,
    Table,
    Field,
    Record,
    Workflow,
    WorkflowStatus,
    WorkflowNodeType,
    WorkflowTriggerType,
    WorkflowInstance,
    WorkflowInstanceStatus,
    BaseMember,
    MemberRole,
)
from app.models.field import FieldType
from app.models.workflow import WorkflowNode, WorkflowTrigger, WorkflowVersion
from app.services.workflow_service import WorkflowService


@pytest.fixture(scope='function')
def workflow_app():
    """为每个工作流测试创建独立应用实例"""
    app = create_app('testing')
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['JWT_SECRET_KEY'] = 'test-jwt-secret'
    app.config['SECRET_KEY'] = 'test-secret-key'
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope='function')
def ctx(workflow_app):
    """每次测试提供应用上下文"""
    with workflow_app.app_context():
        yield


@pytest.fixture(scope='function')
def owner(ctx):
    """创建所有者用户"""
    user = User(email='owner@example.com', name='所有者')
    user.set_password('Test1234!')
    db.session.add(user)
    db.session.commit()
    db.session.refresh(user)
    return user


@pytest.fixture(scope='function')
def base(ctx, owner):
    """创建测试 Base"""
    b = Base(
        name='测试 Base',
        description='测试',
        owner_id=owner.id
    )
    db.session.add(b)
    db.session.commit()
    db.session.refresh(b)
    return b


@pytest.fixture(scope='function')
def table(ctx, base):
    """创建测试表格"""
    t = Table(base_id=base.id, name='测试表格', order=0)
    db.session.add(t)
    db.session.commit()
    db.session.refresh(t)
    return t


@pytest.fixture(scope='function')
def field(ctx, table):
    """创建测试字段"""
    from app.models.field import FieldType
    f = Field(
        table_id=table.id,
        name='状态',
        type=FieldType.SINGLE_LINE_TEXT.value,
        order=0
    )
    db.session.add(f)
    db.session.commit()
    db.session.refresh(f)
    return f


@pytest.fixture(scope='function')
def record(ctx, table, field, owner):
    """创建测试记录"""
    r = Record(
        table_id=table.id,
        values={str(field.id): '待审批'},
        created_by=owner.id,
        updated_by=owner.id
    )
    db.session.add(r)
    db.session.commit()
    db.session.refresh(r)
    return r


class TestWorkflowCRUD:
    """测试工作流 CRUD"""

    def test_create_workflow(self, ctx, base, table, owner):
        """测试创建工作流"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='测试工作流',
            description='用于测试',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {},
                'field_ids': []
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

        assert workflow is not None
        assert workflow.name == '测试工作流'
        assert workflow.status == WorkflowStatus.DRAFT
        assert workflow.base_id == base.id
        assert workflow.table_id == table.id

    def test_get_workflow(self, ctx, base, table, owner):
        """测试获取工作流详情"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='获取测试',
            created_by=owner.id
        )

        result = WorkflowService.get_workflow(workflow.id)
        assert result is not None
        assert result['workflow']['id'] == str(workflow.id)
        assert result['workflow']['name'] == '获取测试'

    def test_update_workflow_name_and_description_in_any_status(self, ctx, base, table, owner):
        """测试名称和描述在任意状态下均可编辑"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='原名称',
            created_by=owner.id
        )

        updated = WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            name='草稿新名称',
            description='草稿描述'
        )
        assert updated is not None
        assert updated.name == '草稿新名称'
        assert updated.description == '草稿描述'

        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)
        updated_after_publish = WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            name='发布后名称',
            description='发布后描述'
        )
        assert updated_after_publish is not None
        assert updated_after_publish.name == '发布后名称'
        assert updated_after_publish.description == '发布后描述'

    def test_update_workflow_table_id_only_in_draft(self, ctx, base, table, owner):
        """测试关联数据表仅草稿状态可变更"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='原名称',
            created_by=owner.id
        )

        another_table = Table(base_id=base.id, name='另一个表', order=1)
        db.session.add(another_table)
        db.session.commit()

        # 草稿状态可以变更数据表
        updated = WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            table_id=another_table.id
        )
        assert updated is not None
        assert updated.table_id == another_table.id

        # 发布后不可变更数据表
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)
        updated_after_publish = WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            table_id=table.id
        )
        assert updated_after_publish is None

    def test_delete_workflow_soft_delete(self, ctx, base, table, owner):
        """测试软删除工作流并取消运行中实例"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='待删除',
            created_by=owner.id
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        instance = WorkflowInstance(
            workflow_id=workflow.id,
            version_number=1,
            trigger_type='record_created',
            status=WorkflowInstanceStatus.RUNNING
        )
        db.session.add(instance)
        db.session.commit()

        success = WorkflowService.delete_workflow(workflow.id, user_id=owner.id)
        assert success is True

        deleted = Workflow.query.get(workflow.id)
        assert deleted.is_deleted is True

        db.session.refresh(instance)
        assert instance.status == WorkflowInstanceStatus.CANCELLED

    def test_list_workflows_filter(self, ctx, base, table, owner):
        """测试工作流列表过滤"""
        WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='草稿工作流',
            created_by=owner.id
        )
        active_wf = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='活动工作流',
            created_by=owner.id
        )
        WorkflowService.publish_workflow(active_wf.id, created_by=owner.id)

        all_list = WorkflowService.list_workflows(base_id=base.id, user_id=owner.id)
        assert len(all_list) == 2

        active_list = WorkflowService.list_workflows(
            base_id=base.id,
            status='active',
            user_id=owner.id
        )
        assert len(active_list) == 1
        assert active_list[0].status == WorkflowStatus.ACTIVE

    def test_create_workflow_normalizes_condition_branches(self, ctx, base, table, owner):
        """测试创建工作流时条件节点 branches 配置被归一化保存"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='条件分支保存测试',
            created_by=owner.id,
            nodes_config=[
                {
                    'node_type': 'condition',
                    'name': '条件',
                    'config': {
                        'branches': [
                            {
                                'id': 'b1',
                                'name': '分支一',
                                'conditions': [{'field_id': 'f1', 'operator': 'equals', 'value': 'a'}],
                                'conjunction': 'and',
                                'target_node_id': None,
                            }
                        ]
                    },
                    'order': 0,
                }
            ],
        )

        node = workflow.nodes.first()
        assert node.node_type == WorkflowNodeType.CONDITION
        assert 'branches' in node.config
        assert len(node.config['branches']) == 1
        assert node.config['branches'][0]['name'] == '分支一'

    def test_update_workflow_migrates_legacy_condition_config(self, ctx, base, table, owner):
        """测试更新工作流时旧条件配置自动迁移为 branches"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='旧条件迁移',
            created_by=owner.id,
        )

        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            nodes_config=[
                {
                    'node_type': 'condition',
                    'name': '条件',
                    'config': {
                        'conditions': [{'field_id': 'f1', 'operator': 'equals', 'value': 'a'}],
                        'conjunction': 'or',
                    },
                    'order': 0,
                }
            ],
        )

        node = workflow.nodes.first()
        assert 'branches' in node.config
        assert len(node.config['branches']) == 1
        assert node.config['branches'][0]['conjunction'] == 'or'
        assert node.config['branches'][0]['name'] == '满足条件'


class TestWorkflowClone:
    """测试工作流克隆"""

    def test_clone_remaps_node_id_references(self, ctx, base, table, owner):
        """克隆工作流时 next_nodes 和 branches.target_node_id 必须映射到新节点 ID

        复现 bug：clone_workflow 原样复制 config 和 next_nodes，但新节点获得新 UUID，
        导致引用指向源工作流的旧节点 ID，画布无法绘制连线。
        """
        # 1. 手动构建源工作流（带条件分支节点和目标节点）
        source_wf = Workflow(
            base_id=base.id,
            table_id=table.id,
            name='源工作流',
            status=WorkflowStatus.ACTIVE,
            current_version=1,
            created_by=owner.id,
        )
        db.session.add(source_wf)
        db.session.flush()

        trigger = WorkflowNode(
            workflow_id=source_wf.id,
            node_type=WorkflowNodeType.TRIGGER,
            name='触发',
            config={},
            order=0,
            next_nodes=[],
        )
        condition = WorkflowNode(
            workflow_id=source_wf.id,
            node_type=WorkflowNodeType.CONDITION,
            name='条件',
            config={'branches': []},
            order=1,
            next_nodes=[],
        )
        action_a = WorkflowNode(
            workflow_id=source_wf.id,
            node_type=WorkflowNodeType.ACTION,
            name='动作 A',
            config={'action_type': 'create_record'},
            order=2,
            next_nodes=[],
        )
        action_b = WorkflowNode(
            workflow_id=source_wf.id,
            node_type=WorkflowNodeType.ACTION,
            name='动作 B',
            config={'action_type': 'create_record'},
            order=3,
            next_nodes=[],
        )
        db.session.add_all([trigger, condition, action_a, action_b])
        db.session.flush()

        # 设置连接关系：trigger -> condition -> [action_a, action_b]
        trigger.next_nodes = [str(condition.id)]
        condition.config = {
            'branches': [
                {
                    'id': 'b1',
                    'name': '分支 1',
                    'conditions': [{'field_id': 'f1', 'operator': 'equals', 'value': 'a'}],
                    'conjunction': 'and',
                    'target_node_id': str(action_a.id),
                },
                {
                    'id': 'b2',
                    'name': '分支 2',
                    'conditions': [{'field_id': 'f1', 'operator': 'equals', 'value': 'b'}],
                    'conjunction': 'and',
                    'target_node_id': str(action_b.id),
                },
            ]
        }
        condition.next_nodes = [str(action_a.id), str(action_b.id)]
        db.session.commit()

        # 2. 克隆工作流
        cloned_wf = WorkflowService.clone_workflow(source_wf.id, user_id=owner.id)
        assert cloned_wf is not None

        # 3. 收集克隆后节点
        cloned_nodes = {n.name: n for n in cloned_wf.nodes.order_by(WorkflowNode.order).all()}
        source_nodes = {n.name: n for n in source_wf.nodes.order_by(WorkflowNode.order).all()}

        # 4. 验证节点 ID 不同（克隆应生成新 UUID）
        for name in ['触发', '条件', '动作 A', '动作 B']:
            assert source_nodes[name].id != cloned_nodes[name].id, \
                f'{name} 节点 ID 应不同'

        cloned_trigger = cloned_nodes['触发']
        cloned_condition = cloned_nodes['条件']
        cloned_action_a = cloned_nodes['动作 A']
        cloned_action_b = cloned_nodes['动作 B']

        # 5. 核心断言：next_nodes 应指向克隆后的节点 ID（而非源工作流的旧 ID）
        assert cloned_trigger.next_nodes == [str(cloned_condition.id)], \
            f"触发节点 next_nodes 应指向克隆的条件节点，实际: {cloned_trigger.next_nodes}"

        assert set(cloned_condition.next_nodes) == {
            str(cloned_action_a.id), str(cloned_action_b.id)
        }, f"条件节点 next_nodes 应指向克隆的动作节点，实际: {cloned_condition.next_nodes}"

        # 6. 核心断言：branches.target_node_id 应指向克隆后的节点 ID
        cloned_branches = cloned_condition.config['branches']
        assert cloned_branches[0]['target_node_id'] == str(cloned_action_a.id), \
            f"分支 1 target_node_id 应指向克隆的动作 A，实际: {cloned_branches[0]['target_node_id']}"
        assert cloned_branches[1]['target_node_id'] == str(cloned_action_b.id), \
            f"分支 2 target_node_id 应指向克隆的动作 B，实际: {cloned_branches[1]['target_node_id']}"

        # 7. 确保源工作流的引用未被破坏
        assert source_nodes['触发'].next_nodes == [str(source_nodes['条件'].id)]
        assert source_nodes['条件'].config['branches'][0]['target_node_id'] == str(source_nodes['动作 A'].id)

    def test_clone_preserves_basic_fields(self, ctx, base, table, owner):
        """克隆应保留节点类型、名称、order、config 中的非 ID 字段"""
        source_wf = Workflow(
            base_id=base.id,
            table_id=table.id,
            name='源',
            status=WorkflowStatus.DRAFT,
            current_version=0,
            created_by=owner.id,
        )
        db.session.add(source_wf)
        db.session.flush()

        # 创建一个 webhook 节点（config 含 webhook_id，不应被重映射）
        webhook_node = WorkflowNode(
            workflow_id=source_wf.id,
            node_type=WorkflowNodeType.WEBHOOK,
            name='通知',
            config={
                'webhook_mode': 'existing',
                'webhook_id': 'wh-fixed-id-123',
            },
            order=0,
            next_nodes=[],
        )
        db.session.add(webhook_node)
        db.session.commit()

        cloned_wf = WorkflowService.clone_workflow(source_wf.id, user_id=owner.id)
        cloned_node = cloned_wf.nodes.first()

        assert cloned_node.name == '通知'
        assert cloned_node.node_type == WorkflowNodeType.WEBHOOK
        assert cloned_node.order == 0
        # webhook_id 是外部资源 ID，不应被重映射
        assert cloned_node.config['webhook_id'] == 'wh-fixed-id-123'
        assert cloned_node.config['webhook_mode'] == 'existing'


class TestWorkflowStatus:
    """测试工作流状态管理"""

    def test_publish_workflow(self, ctx, base, table, owner):
        """测试发布工作流生成版本快照"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='发布测试',
            created_by=owner.id,
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'order': 0}
            ]
        )

        published = WorkflowService.publish_workflow(workflow.id, created_by=owner.id)
        assert published is not None
        assert published.status == WorkflowStatus.ACTIVE
        assert published.current_version == 1

        result = WorkflowService.get_workflow(workflow.id)
        assert result['current_version'] is not None
        assert result['current_version']['version_number'] == 1

    def test_pause_and_resume_workflow(self, ctx, base, table, owner):
        """测试暂停与恢复工作流"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='状态测试',
            created_by=owner.id
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        paused = WorkflowService.pause_workflow(workflow.id, user_id=owner.id)
        assert paused.status == WorkflowStatus.PAUSED

        resumed = WorkflowService.resume_workflow(workflow.id, user_id=owner.id)
        assert resumed.status == WorkflowStatus.ACTIVE


class TestMatchTriggers:
    """测试触发器匹配逻辑"""

    def test_match_record_created_without_filter(self, ctx, base, table, owner, record):
        """测试无条件记录创建触发"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='无条件触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {}
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record
        )
        assert len(matched) == 1
        assert matched[0].id == workflow.id

    def test_match_with_eq_filter(self, ctx, base, table, owner, field):
        """测试等于过滤条件"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='条件触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {
                            'field_id': str(field.id),
                            'operator': 'equals',
                            'value': '待审批'
                        }
                    ]
                }
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        record_match = Record(
            table_id=table.id,
            values={str(field.id): '待审批'},
            created_by=owner.id
        )
        record_no_match = Record(
            table_id=table.id,
            values={str(field.id): '已完成'},
            created_by=owner.id
        )
        db.session.add_all([record_match, record_no_match])
        db.session.commit()

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_match
        )
        assert len(matched) == 1

        not_matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_no_match
        )
        assert len(not_matched) == 0

    def test_match_with_contains_filter(self, ctx, base, table, owner, field):
        """测试包含过滤条件"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='包含触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {
                            'field_id': str(field.id),
                            'operator': 'contains',
                            'value': '审批'
                        }
                    ]
                }
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        record = Record(
            table_id=table.id,
            values={str(field.id): '待审批事项'},
            created_by=owner.id
        )
        db.session.add(record)
        db.session.commit()

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record
        )
        assert len(matched) == 1

    def test_match_draft_workflow_not_triggered(self, ctx, base, table, owner, record):
        """测试草稿状态工作流不会被触发"""
        WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='草稿不触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {}
            }
        )

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record
        )
        assert len(matched) == 0

    def test_match_unknown_event_type(self, ctx, base, table, record):
        """测试未知事件类型返回空列表"""
        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='unknown_event',
            record=record
        )
        assert matched == []

    def test_match_record_updated_with_field_ids_and_is_not_empty(self, ctx, base, table, owner, field):
        """测试 record_updated 监听指定字段且字段不为空时触发"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='record_updated 标题字段触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_updated',
                'field_ids': [str(field.id)],
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {
                            'field_id': str(field.id),
                            'operator': 'isNotEmpty'
                        }
                    ]
                }
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        # 标题字段已更新为不为空（模拟 RecordService 更新后的记录状态）
        record = Record(
            table_id=table.id,
            values={str(field.id): '新标题'},
            created_by=owner.id
        )
        db.session.add(record)
        db.session.commit()

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_updated',
            record=record,
            changes={
                str(field.id): {'old_value': '', 'new_value': '新标题'}
            }
        )
        assert len(matched) == 1
        assert matched[0].id == workflow.id

    def test_match_record_updated_ignores_unlistened_fields(self, ctx, base, table, owner, field):
        """测试 record_updated 未更新监听字段时不触发"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='record_updated 未监听字段不触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_updated',
                'field_ids': [str(field.id)],
                'filter_config': {}
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        other_field = Field(
            table_id=table.id,
            name='其他字段',
            type=FieldType.SINGLE_LINE_TEXT.value,
            order=1
        )
        db.session.add(other_field)
        db.session.commit()

        record = Record(
            table_id=table.id,
            values={str(field.id): '标题', str(other_field.id): '旧值'},
            created_by=owner.id
        )
        db.session.add(record)
        db.session.commit()

        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_updated',
            record=record,
            changes={
                str(other_field.id): {'old_value': '旧值', 'new_value': '新值'}
            }
        )
        assert len(matched) == 0

    def test_update_workflow_preserves_frontend_operator(self, ctx, base, table, owner, field):
        """测试 update_workflow 保存触发器时保留前端操作符（不做转换）"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='操作符保留测试',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_updated',
                'field_ids': [str(field.id)],
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {'field_id': str(field.id), 'operator': 'isNotEmpty'}
                    ]
                }
            }
        )

        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            trigger_config={
                'trigger_type': 'record_updated',
                'field_ids': [str(field.id)],
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {'field_id': str(field.id), 'operator': 'isNotEmpty'}
                    ]
                }
            }
        )

        trigger = workflow.triggers.first()
        assert trigger is not None
        # 验证 conjunction 字段被保留
        assert trigger.filter_config['conjunction'] == 'and'
        # 验证前端操作符原样入库，不做任何转换
        assert trigger.filter_config['conditions'][0]['operator'] == 'isNotEmpty'


class TestWorkflowPermission:
    """测试工作流权限控制"""

    def test_viewer_cannot_create_workflow(self, ctx, base, table, owner):
        """测试 VIEWER 无法创建工作流"""
        viewer = User(email='viewer_perm@example.com', name='浏览者权限')
        viewer.set_password('Test1234!')
        db.session.add(viewer)
        db.session.commit()

        member = BaseMember(base_id=base.id, user_id=viewer.id, role=MemberRole.VIEWER)
        db.session.add(member)
        db.session.commit()

        with pytest.raises(Exception):
            WorkflowService.create_workflow(
                base_id=base.id,
                table_id=table.id,
                name='viewer 创建',
                created_by=viewer.id
            )


class TestWorkflowVersion:
    """测试 WorkflowVersion 模型"""

    def test_to_dict_includes_creator_name(self, ctx, owner, base, table):
        """测试 WorkflowVersion.to_dict 包含创建者名称"""
        workflow = Workflow(
            id=uuid.uuid4(),
            base_id=base.id,
            table_id=table.id,
            name='测试工作流',
            status=WorkflowStatus.ACTIVE,
            current_version=1,
            created_by=owner.id
        )
        version = WorkflowVersion(
            id=uuid.uuid4(),
            workflow_id=workflow.id,
            version_number=1,
            config_snapshot={'nodes': [], 'triggers': []},
            created_by=owner.id,
            created_at=datetime.now(timezone.utc)
        )
        version.creator = owner

        data = version.to_dict()

        assert data['created_by'] == str(owner.id)
        assert data['created_by_name'] == owner.name

    def test_to_dict_without_creator(self, ctx):
        """测试 WorkflowVersion.to_dict 在无创建者时返回 None"""
        version = WorkflowVersion(
            id=uuid.uuid4(),
            workflow_id=uuid.uuid4(),
            version_number=1,
            config_snapshot={'nodes': [], 'triggers': []},
            created_by=None,
            created_at=datetime.now(timezone.utc)
        )

        data = version.to_dict()

        assert data['created_by'] is None
        assert data['created_by_name'] is None


class TestEvalOperator:
    """测试操作符评估"""

    def test_is_not_empty_with_value(self):
        """测试 is_not_empty：有值时返回 True"""
        assert WorkflowService._eval_operator('hello', 'isNotEmpty', None) is True

    def test_is_not_empty_with_empty_string(self):
        """测试 is_not_empty：空字符串返回 False"""
        assert WorkflowService._eval_operator('', 'isNotEmpty', None) is False

    def test_is_not_empty_with_none(self):
        """测试 is_not_empty：None 返回 False"""
        assert WorkflowService._eval_operator(None, 'isNotEmpty', None) is False

    def test_is_empty_with_none(self):
        """测试 is_empty：None 返回 True"""
        assert WorkflowService._eval_operator(None, 'isEmpty', None) is True

    def test_is_empty_with_empty_string(self):
        """测试 is_empty：空字符串返回 True"""
        assert WorkflowService._eval_operator('', 'isEmpty', None) is True

    def test_is_empty_with_value(self):
        """测试 is_empty：有值返回 False"""
        assert WorkflowService._eval_operator('hello', 'isEmpty', None) is False

    def test_not_equals_operator(self):
        """测试 notEquals 不等于操作符"""
        assert WorkflowService._eval_operator('a', 'notEquals', 'b') is True
        assert WorkflowService._eval_operator('a', 'notEquals', 'a') is False

    def test_gte_lte_operators(self):
        """测试 greaterThanOrEqual/lessThanOrEqual 操作符"""
        assert WorkflowService._eval_operator(5, 'greaterThanOrEqual', 5) is True
        assert WorkflowService._eval_operator(5, 'greaterThanOrEqual', 6) is False
        assert WorkflowService._eval_operator(5, 'lessThanOrEqual', 5) is True
        assert WorkflowService._eval_operator(5, 'lessThanOrEqual', 4) is False

    def test_startswith_endswith(self):
        """测试 startsWith/endsWith 操作符"""
        assert WorkflowService._eval_operator('hello world', 'startsWith', 'hello') is True
        assert WorkflowService._eval_operator('hello world', 'endsWith', 'world') is True
        assert WorkflowService._eval_operator('hello world', 'startsWith', 'world') is False

    def test_isAnyOf_isNoneOf_operators(self):
        """测试 isAnyOf/isNoneOf 操作符"""
        assert WorkflowService._eval_operator('a', 'isAnyOf', ['a', 'b']) is True
        assert WorkflowService._eval_operator('c', 'isAnyOf', ['a', 'b']) is False
        assert WorkflowService._eval_operator('c', 'isNoneOf', ['a', 'b']) is True

    def test_match_triggers_with_is_not_empty_filter(self, ctx, base, table, owner, field):
        """测试 is_not_empty 触发条件实际匹配"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='is_not_empty 触发',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {
                            'field_id': str(field.id),
                            'operator': 'isNotEmpty'
                        }
                    ]
                }
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        record_with_value = Record(
            table_id=table.id,
            values={str(field.id): '有值'},
            created_by=owner.id
        )
        record_empty = Record(
            table_id=table.id,
            values={str(field.id): ''},
            created_by=owner.id
        )
        db.session.add_all([record_with_value, record_empty])
        db.session.commit()

        # 有值时应触发
        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_with_value
        )
        assert len(matched) == 1
        assert matched[0].id == workflow.id

        # 空值时不应触发
        not_matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_empty
        )
        assert len(not_matched) == 0

    def test_match_triggers_with_frontend_isNotEmpty_operator(self, ctx, base, table, owner, field):
        """测试前端操作符 isNotEmpty 能正确匹配"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='isNotEmpty 前端操作符测试',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {
                    'conjunction': 'and',
                    'conditions': [
                        {
                            'field_id': str(field.id),
                            'operator': 'isNotEmpty'
                        }
                    ]
                }
            }
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        record_with_value = Record(
            table_id=table.id,
            values={str(field.id): '有值'},
            created_by=owner.id
        )
        record_empty = Record(
            table_id=table.id,
            values={str(field.id): ''},
            created_by=owner.id
        )
        db.session.add_all([record_with_value, record_empty])
        db.session.commit()

        # 有值时应触发
        matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_with_value
        )
        assert len(matched) == 1
        assert matched[0].id == workflow.id

        # 空值时不应触发
        not_matched = WorkflowService.match_triggers(
            table_id=table.id,
            event_type='record_created',
            record=record_empty
        )
        assert len(not_matched) == 0


    def test_evaluate_filter_condition_with_frontend_operator(self):
        """测试 _evaluate_filter_condition 接收前端操作符"""
        condition = {'field_id': 'f1', 'operator': 'isNotEmpty'}
        record_values = {'f1': '有值'}
        assert WorkflowService._evaluate_filter_condition(condition, record_values, None) is True

        condition_empty = {'field_id': 'f1', 'operator': 'isEmpty'}
        assert WorkflowService._evaluate_filter_condition(condition_empty, {'f1': ''}, None) is True

        condition_eq = {'field_id': 'f1', 'operator': 'equals', 'value': 'hello'}
        assert WorkflowService._evaluate_filter_condition(condition_eq, {'f1': 'hello'}, None) is True

    def test_evaluate_filter_condition_without_conjunction_field(self):
        """测试 filter_config 缺失 conjunction 字段时仍按 'and' 求值

        前端 filterConjunction 在用户未修改 radio 时不会显式写入 conjunction 字段，
        导致存储的 filter_config 形如 {'conditions': [...]} 而无 conjunction。
        后端应默认按 'and' 处理，而非误判为叶子条件。
        """
        # 无 conjunction 字段，只有 conditions 数组 —— 应识别为 group，默认 'and'
        condition_no_conj = {
            'conditions': [
                {'field_id': 'f1', 'operator': 'isNotEmpty'}
            ]
        }
        record_values = {'f1': '有值'}
        assert WorkflowService._evaluate_filter_condition(condition_no_conj, record_values, None) is True

        # 值为空时 isNotEmpty 应返回 False
        assert WorkflowService._evaluate_filter_condition(condition_no_conj, {'f1': ''}, None) is False

        # 多条件无 conjunction，默认 'and' 求值
        condition_multi = {
            'conditions': [
                {'field_id': 'f1', 'operator': 'isNotEmpty'},
                {'field_id': 'f2', 'operator': 'equals', 'value': 'hello'}
            ]
        }
        # 两个条件都满足
        assert WorkflowService._evaluate_filter_condition(condition_multi, {'f1': '值', 'f2': 'hello'}, None) is True
        # 第二个条件不满足（and 语义）
        assert WorkflowService._evaluate_filter_condition(condition_multi, {'f1': '值', 'f2': 'world'}, None) is False


class TestSpecifiedTimeTrigger:
    """测试指定时间触发类型"""

    def test_specified_time_trigger_type_exists(self):
        """测试 WorkflowTriggerType 包含 specified_time"""
        assert WorkflowTriggerType.SPECIFIED_TIME.value == 'specified_time'

    def test_create_workflow_with_specified_time_trigger(self, ctx, base, table, owner):
        """测试可以使用 specified_time 触发类型创建工作流"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时触发工作流',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {
                    'schedule': {
                        'start_date': '2026-06-28',
                        'start_time': '23:55',
                        'repeat_type': 'custom',
                        'custom_interval': 1,
                        'custom_unit': 'day',
                        'end_type': 'end_date',
                        'end_date': '2028-06-27'
                    }
                }
            }
        )

        trigger = workflow.triggers.first()
        assert trigger is not None
        assert trigger.trigger_type == WorkflowTriggerType.SPECIFIED_TIME
        assert trigger.filter_config['schedule']['repeat_type'] == 'custom'

    def test_validate_schedule_config_missing_required_fields(self):
        """测试必填字段缺失时抛出 ValueError"""
        valid_schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'no_repeat',
            'end_type': 'never'
        }
        required_fields = ['start_date', 'start_time', 'repeat_type', 'end_type']
        for field in required_fields:
            invalid = {k: v for k, v in valid_schedule.items() if k != field}
            with pytest.raises(ValueError) as exc:
                WorkflowService._validate_schedule_config(invalid)
            assert field in str(exc.value)

    def test_validate_schedule_config_invalid_repeat_type(self):
        """测试 repeat_type 不在合法集合时报错"""
        schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'hourly',
            'end_type': 'never'
        }
        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_schedule_config(schedule)
        assert 'repeat_type' in str(exc.value) or '重复类型' in str(exc.value)

    def test_validate_schedule_config_custom_requires_positive_interval(self):
        """测试 custom 重复模式要求正整数 interval"""
        base = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'custom',
            'custom_unit': 'day',
            'end_type': 'never'
        }
        for interval in [0, -1, 'one', None]:
            schedule = {**base, 'custom_interval': interval}
            with pytest.raises(ValueError) as exc:
                WorkflowService._validate_schedule_config(schedule)
            assert 'custom_interval' in str(exc.value) or '间隔' in str(exc.value)

    def test_validate_schedule_config_custom_requires_valid_unit(self):
        """测试 custom 重复模式要求合法 unit"""
        base = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'custom',
            'custom_interval': 1,
            'end_type': 'never'
        }
        for unit in ['hour', 'minute', None, '']:
            schedule = {**base, 'custom_unit': unit}
            with pytest.raises(ValueError) as exc:
                WorkflowService._validate_schedule_config(schedule)
            assert 'custom_unit' in str(exc.value) or '单位' in str(exc.value)

    def test_validate_schedule_config_end_date_required_when_end_date_mode(self):
        """测试 end_type=end_date 时 end_date 必填"""
        schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'daily',
            'end_type': 'end_date'
        }
        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_schedule_config(schedule)
            assert 'end_date' in str(exc.value)

    def test_validate_schedule_config_end_date_not_earlier_than_start(self):
        """测试截止日期不能早于开始日期"""
        schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'daily',
            'end_type': 'end_date',
            'end_date': '2026-06-27'
        }
        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_schedule_config(schedule)
        assert 'end_date' in str(exc.value) or '早于' in str(exc.value) or '不能' in str(exc.value)

    def test_validate_schedule_config_returns_timezone_aware_start_datetime(self):
        """测试返回带时区的 start_datetime"""
        schedule = {
            'start_date': '2028-06-27',
            'start_time': '23:55',
            'repeat_type': 'no_repeat',
            'end_type': 'never',
            'timezone': 'Asia/Shanghai'
        }
        start_dt = WorkflowService._validate_schedule_config(schedule)
        assert start_dt.tzinfo is not None
        assert start_dt.year == 2028
        assert start_dt.month == 6
        assert start_dt.day == 27
        assert start_dt.hour == 23
        assert start_dt.minute == 55

    def test_validate_schedule_config_no_repeat_must_be_future(self):
        """测试 no_repeat 模式下开始时间必须在当前 UTC 时间之后"""
        now = datetime.now(timezone.utc)
        past = now - timedelta(days=1)
        schedule = {
            'start_date': past.strftime('%Y-%m-%d'),
            'start_time': past.strftime('%H:%M'),
            'repeat_type': 'no_repeat',
            'end_type': 'never'
        }
        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_schedule_config(schedule)
        assert '当前' in str(exc.value) or '之后' in str(exc.value) or '开始时间' in str(exc.value)

    def test_validate_workflow_config_validates_specified_time_schedule(self, ctx, base, table, owner):
        """测试发布 specified_time 工作流时校验 schedule"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时发布校验',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {
                    'schedule': {
                        'start_date': '2028-06-27',
                        'start_time': '23:55',
                        'repeat_type': 'no_repeat',
                        'end_type': 'never'
                    }
                }
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        # 合法的 schedule 应能发布
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)
        assert workflow.status == WorkflowStatus.ACTIVE

    def test_validate_workflow_config_rejects_invalid_specified_time_schedule(self, ctx, base, table, owner):
        """测试发布时非法 schedule 阻止发布"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时发布校验失败',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {
                    'schedule': {
                        'start_date': '2026-06-28',
                        'start_time': '23:55',
                        'repeat_type': 'invalid_type',
                        'end_type': 'never'
                    }
                }
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        with pytest.raises(ValueError):
            WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

    def test_create_workflow_preserves_schedule_config(self, ctx, base, table, owner):
        """测试 create_workflow 保存 specified_time 时不会误清理 schedule"""
        schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'weekly',
            'end_type': 'end_date',
            'end_date': '2028-06-27'
        }
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时配置保留',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': schedule}
            }
        )
        trigger = workflow.triggers.first()
        assert trigger.filter_config.get('schedule') == schedule

    def test_update_workflow_preserves_schedule_config(self, ctx, base, table, owner):
        """测试 update_workflow 保存 specified_time 时不会误清理 schedule"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时配置保留更新',
            created_by=owner.id
        )
        schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'monthly',
            'end_type': 'never'
        }
        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': schedule}
            }
        )
        trigger = workflow.triggers.first()
        assert trigger.filter_config.get('schedule') == schedule

    def test_update_workflow_rejects_invalid_specified_time_schedule(self, ctx, base, table, owner):
        """测试 update_workflow 更新为 specified_time 时非法 schedule 应阻止更新"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时配置非法更新',
            created_by=owner.id
        )
        invalid_schedule = {
            'start_date': '2026-06-28',
            'start_time': '23:55',
            'repeat_type': 'invalid_type',
            'end_type': 'never'
        }
        with pytest.raises(ValueError):
            WorkflowService.update_workflow(
                workflow_id=workflow.id,
                user_id=owner.id,
                trigger_config={
                    'trigger_type': 'specified_time',
                    'filter_config': {'schedule': invalid_schedule}
                }
            )


class TestValidateRecordTimeConfig:
    """record_time_reached 触发器配置校验测试"""

    def test_missing_time_field_id(self, ctx, base, table, owner):
        """time_field_id 缺失时应抛出 ValueError"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='缺少时间字段',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None

        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_record_time_config(trigger, table.id)
        assert '时间字段' in str(exc.value)

    def test_non_date_field(self, ctx, base, table, owner, field):
        """time_field_id 指向非日期字段时应抛出 ValueError"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='非日期字段',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(field.id)},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None

        with pytest.raises(ValueError) as exc:
            WorkflowService._validate_record_time_config(trigger, table.id)
        assert '日期' in str(exc.value) or '类型' in str(exc.value)

    def test_valid_date_field(self, ctx, base, table, owner):
        """time_field_id 指向日期字段时应通过校验"""
        date_field = Field(
            table_id=table.id,
            name='截止日期',
            type=FieldType.DATE.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='日期字段校验',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_field.id)},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None

        # 不应抛出异常
        WorkflowService._validate_record_time_config(trigger, table.id)

    def test_valid_date_time_field(self, ctx, base, table, owner):
        """time_field_id 指向日期时间字段时应通过校验"""
        date_time_field = Field(
            table_id=table.id,
            name='截止时间',
            type=FieldType.DATE_TIME.value,
            order=1,
        )
        db.session.add(date_time_field)
        db.session.commit()

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='日期时间字段校验',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_time_field.id)},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None

        # 不应抛出异常
        WorkflowService._validate_record_time_config(trigger, table.id)

    def test_publish_record_time_reached_validates_config(self, ctx, base, table, owner):
        """发布 record_time_reached 工作流时校验 time_field_id"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='发布校验',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {},
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        with pytest.raises(ValueError):
            WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

    def test_publish_record_time_reached_with_valid_field(self, ctx, base, table, owner):
        """发布 record_time_reached 工作流时合法 time_field_id 应通过"""
        date_field = Field(
            table_id=table.id,
            name='截止日期',
            type=FieldType.DATE.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='合法发布',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_field.id)},
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        with patch('app.services.workflow_service.workflow_scheduler_service'):
            published = WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        assert published.status == WorkflowStatus.ACTIVE

    def test_create_workflow_preserves_time_field_id(self, ctx, base, table, owner):
        """测试 create_workflow 保存 record_time_reached 时保留 time_field_id"""
        date_field = Field(
            table_id=table.id,
            name='截止时间',
            type=FieldType.DATE_TIME.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='时间字段保留',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_field.id)},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None
        assert trigger.filter_config.get('time_field_id') == str(date_field.id)

    def test_update_workflow_preserves_time_field_id(self, ctx, base, table, owner):
        """测试 update_workflow 保存 record_time_reached 时保留 time_field_id"""
        date_field = Field(
            table_id=table.id,
            name='截止日期',
            type=FieldType.DATE.value,
            order=1,
        )
        db.session.add(date_field)
        db.session.commit()

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='时间字段保留更新',
            created_by=owner.id,
        )
        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            trigger_config={
                'trigger_type': 'record_time_reached',
                'filter_config': {'time_field_id': str(date_field.id)},
            },
        )
        trigger = workflow.triggers.first()
        assert trigger is not None
        assert trigger.filter_config.get('time_field_id') == str(date_field.id)


class TestWorkflowStatusSchedulerSync:
    """测试工作流状态变更与调度器同步"""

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

    def test_publish_specified_time_schedules_workflow(self, ctx, base, table, owner):
        """发布 specified_time 工作流后应注册调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='定时发布调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': self._future_schedule()}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            published = WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        assert published.status == WorkflowStatus.ACTIVE
        mock_scheduler.schedule_workflow.assert_called_once_with(workflow.id)

    def test_publish_non_specified_time_does_not_schedule(self, ctx, base, table, owner):
        """发布非 specified_time 工作流后不应注册调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='事件发布不调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            published = WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        assert published.status == WorkflowStatus.ACTIVE
        mock_scheduler.schedule_workflow.assert_not_called()

    def test_pause_workflow_unschedules(self, ctx, base, table, owner):
        """暂停工作流后应移除调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='暂停移除调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': self._future_schedule()}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            paused = WorkflowService.pause_workflow(workflow.id, user_id=owner.id)

        assert paused.status == WorkflowStatus.PAUSED
        mock_scheduler.unschedule_workflow.assert_called_once_with(workflow.id)

    def test_resume_workflow_schedules(self, ctx, base, table, owner):
        """恢复工作流后应重新注册调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='恢复重新调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': self._future_schedule()}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)
        WorkflowService.pause_workflow(workflow.id, user_id=owner.id)

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            resumed = WorkflowService.resume_workflow(workflow.id, user_id=owner.id)

        assert resumed.status == WorkflowStatus.ACTIVE
        mock_scheduler.schedule_workflow.assert_called_once_with(workflow.id)

    def test_archive_workflow_unschedules(self, ctx, base, table, owner):
        """归档工作流后应移除调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='归档移除调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': self._future_schedule()}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            archived = WorkflowService.archive_workflow(workflow.id, user_id=owner.id)

        assert archived.status == WorkflowStatus.ARCHIVED
        mock_scheduler.unschedule_workflow.assert_called_once_with(workflow.id)

    def test_delete_workflow_unschedules(self, ctx, base, table, owner):
        """删除工作流后应移除调度任务"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='删除移除调度',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'specified_time',
                'filter_config': {'schedule': self._future_schedule()}
            },
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'config': {}, 'order': 0}
            ]
        )
        WorkflowService.publish_workflow(workflow.id, created_by=owner.id)

        with patch('app.services.workflow_service.workflow_scheduler_service') as mock_scheduler:
            deleted = WorkflowService.delete_workflow(workflow.id, user_id=owner.id)

        assert deleted is True
        mock_scheduler.unschedule_workflow.assert_called_once_with(workflow.id)


class TestCleanFilterConfig:
    """测试空条件清理"""

    def test_clean_empty_conditions(self):
        """测试空 conditions 数组被清理为空 dict"""
        result = WorkflowService._clean_filter_config({'conjunction': 'and', 'conditions': []})
        assert result == {}

    def test_clean_non_empty_conditions(self):
        """测试非空 conditions 不被清理"""
        config = {'conjunction': 'and', 'conditions': [{'field_id': 'f1', 'operator': 'equals', 'value': 'v1'}]}
        result = WorkflowService._clean_filter_config(config)
        assert result == config

    def test_clean_empty_dict(self):
        """测试空 dict 保持不变"""
        result = WorkflowService._clean_filter_config({})
        assert result == {}

    def test_clean_none(self):
        """测试 None 返回空 dict"""
        result = WorkflowService._clean_filter_config(None)
        assert result == {}

    def test_create_workflow_cleans_empty_conditions(self, ctx, base, table, owner):
        """测试创建工作流时清理空条件"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='空条件测试',
            created_by=owner.id,
            trigger_config={
                'trigger_type': 'record_created',
                'filter_config': {'conjunction': 'and', 'conditions': []}
            }
        )
        trigger = workflow.triggers.first()
        assert trigger is not None
        assert trigger.filter_config == {}


class TestWorkflowNodeUILayout:
    """测试工作流节点 UI 布局字段"""

    def test_create_workflow_persists_ui_layout(self, ctx, base, table, owner):
        """测试 create_workflow 保存节点 ui_layout"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='UI 布局测试',
            created_by=owner.id,
            nodes_config=[
                {
                    'node_type': 'trigger',
                    'name': '触发',
                    'config': {},
                    'order': 0,
                    'next_nodes': [],
                    'ui_layout': {'x': 100, 'y': 200}
                }
            ]
        )
        node = workflow.nodes.first()
        assert node is not None
        assert node.ui_layout == {'x': 100, 'y': 200}
        assert node.to_dict()['ui_layout'] == {'x': 100, 'y': 200}

    def test_update_workflow_persists_ui_layout(self, ctx, base, table, owner):
        """测试 update_workflow 保存节点 ui_layout"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='UI 布局更新测试',
            created_by=owner.id
        )
        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            nodes_config=[
                {
                    'node_type': 'action',
                    'name': '更新记录',
                    'config': {'action_type': 'update_record'},
                    'order': 0,
                    'next_nodes': [],
                    'ui_layout': {'x': 50, 'y': 80}
                }
            ]
        )
        node = WorkflowNode.query.filter_by(workflow_id=workflow.id).first()
        assert node is not None
        assert node.ui_layout == {'x': 50, 'y': 80}

    def test_update_workflow_preserves_uuid_nodes_and_templates(self, ctx, base, table, owner):
        """update_workflow 的 nodes_config 路径保留节点 ID 与模板引用（issue #83）"""
        webhook_id = str(uuid.uuid4())
        update_id = str(uuid.uuid4())
        template = f'{{{{node_outputs.{webhook_id}.result}}}}'

        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='节点 ID 稳定性测试',
            created_by=owner.id
        )
        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            nodes_config=[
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
        )

        nodes = WorkflowNode.query.filter_by(workflow_id=workflow.id).order_by(WorkflowNode.order).all()
        assert [str(node.id) for node in nodes] == [webhook_id, update_id]
        assert nodes[0].next_nodes == [update_id]
        assert nodes[1].config['updates'][0]['value_template'] == template

    def test_ui_layout_default_to_empty_dict(self, ctx, base, table, owner):
        """测试未提供 ui_layout 时默认返回空对象"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='默认布局测试',
            created_by=owner.id,
            nodes_config=[
                {'node_type': 'trigger', 'name': '触发', 'order': 0}
            ]
        )
        node = workflow.nodes.first()
        assert node.to_dict()['ui_layout'] == {}

    def test_ui_layout_excluded_from_content_fingerprint(self, ctx, base, table, owner):
        """测试 ui_layout 不参与版本内容指纹"""
        workflow = WorkflowService.create_workflow(
            base_id=base.id,
            table_id=table.id,
            name='指纹排除测试',
            created_by=owner.id,
            nodes_config=[
                {
                    'node_type': 'trigger',
                    'name': '触发',
                    'order': 0,
                    'ui_layout': {'x': 0, 'y': 0}
                }
            ]
        )
        fingerprint_before = WorkflowService._build_content_fingerprint(workflow)

        # 仅修改 ui_layout
        WorkflowService.update_workflow(
            workflow_id=workflow.id,
            user_id=owner.id,
            nodes_config=[
                {
                    'node_type': 'trigger',
                    'name': '触发',
                    'order': 0,
                    'ui_layout': {'x': 999, 'y': 999}
                }
            ]
        )
        fingerprint_after = WorkflowService._build_content_fingerprint(workflow)
        assert fingerprint_before == fingerprint_after
        assert 'ui_layout' not in fingerprint_before['nodes'][0]
        assert 'ui_layout' not in fingerprint_after['nodes'][0]

    def test_extract_content_from_snapshot_excludes_ui_layout(self, ctx):
        """测试从快照提取业务字段时排除 ui_layout"""
        snapshot = {
            'name': '快照',
            'nodes': [
                {
                    'node_type': 'trigger',
                    'name': '触发',
                    'config': {},
                    'order': 0,
                    'next_nodes': [],
                    'ui_layout': {'x': 1, 'y': 2}
                }
            ],
            'triggers': []
        }
        content = WorkflowService._extract_content_from_snapshot(snapshot)
        assert 'ui_layout' not in content['nodes'][0]
        assert content['nodes'][0]['node_type'] == 'trigger'
