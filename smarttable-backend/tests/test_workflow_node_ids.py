"""工作流节点 ID 稳定性与模板引用重写测试（issue #83）"""
import uuid
from unittest.mock import MagicMock, patch

from app.services.workflow._node_ids import (
    normalize_uuid,
    prepare_nodes_for_persistence,
    remap_node_references,
)


def test_prepare_nodes_preserves_valid_uuid_ids_and_templates():
    node_a = str(uuid.uuid4())
    node_b = str(uuid.uuid4())
    nodes = [
        {
            'id': node_a,
            'node_type': 'trigger_webhook',
            'next_nodes': [node_b],
            'config': {},
        },
        {
            'id': node_b,
            'node_type': 'update_record',
            'next_nodes': [],
            'config': {
                'updates': [
                    {
                        'value_template': f'{{{{node_outputs.{node_a}.result}}}}'
                    }
                ]
            },
        },
    ]

    prepared, id_map = prepare_nodes_for_persistence(nodes)

    assert prepared[0]['id'] == node_a
    assert prepared[1]['id'] == node_b
    assert id_map[node_a] == node_a
    assert prepared[0]['next_nodes'] == [node_b]
    assert prepared[1]['config']['updates'][0]['value_template'] == (
        f'{{{{node_outputs.{node_a}.result}}}}'
    )


def test_prepare_nodes_remaps_temporary_ids_everywhere():
    temp_webhook = 'temp-webhook-node'
    temp_update = 'temp-update-node'
    nodes = [
        {
            'id': temp_webhook,
            'node_type': 'trigger_webhook',
            'next_nodes': [temp_update],
            'config': {},
        },
        {
            'id': temp_update,
            'node_type': 'update_record',
            'next_nodes': [],
            'config': {
                'updates': [
                    {
                        'value_template': f'{{{{node_outputs.{temp_webhook}.result}}}}',
                    },
                    {
                        'value_template': f'{{{{NODE_OUTPUTS["{temp_webhook}"].result}}}}',
                    },
                ],
                'condition': {
                    'branches': [
                        {'target_node_id': temp_webhook}
                    ],
                    'data_source': {'node_id': temp_webhook},
                    'loop_body_nodes': [
                        {'id': temp_webhook, 'next_nodes': [temp_update]}
                    ],
                },
            },
        },
    ]

    prepared, id_map = prepare_nodes_for_persistence(nodes)

    new_webhook = id_map[temp_webhook]
    new_update = id_map[temp_update]
    assert normalize_uuid(new_webhook) == new_webhook
    assert normalize_uuid(new_update) == new_update
    assert new_webhook != temp_webhook

    assert prepared[0]['id'] == new_webhook
    assert prepared[0]['next_nodes'] == [new_update]
    assert prepared[1]['id'] == new_update

    config = prepared[1]['config']
    assert config['updates'][0]['value_template'] == (
        f'{{{{node_outputs.{new_webhook}.result}}}}'
    )
    assert config['updates'][1]['value_template'] == (
        f'{{{{NODE_OUTPUTS["{new_webhook}"].result}}}}'
    )
    assert config['condition']['branches'][0]['target_node_id'] == new_webhook
    assert config['condition']['data_source']['node_id'] == new_webhook
    assert config['condition']['loop_body_nodes'][0]['id'] == new_webhook
    assert config['condition']['loop_body_nodes'][0]['next_nodes'] == [new_update]


def test_prepare_nodes_avoids_ids_used_by_other_workflows():
    used_id = str(uuid.uuid4())
    template = f'{{{{node_outputs.{used_id}.result}}}}'
    nodes = [
        {
            'id': used_id,
            'node_type': 'trigger_webhook',
            'next_nodes': [used_id],
            'config': {'updates': [{'value_template': template}]},
        }
    ]

    prepared, id_map = prepare_nodes_for_persistence(nodes, reserved_ids={used_id})

    new_id = id_map[used_id]
    assert new_id != used_id
    assert prepared[0]['id'] == new_id
    assert prepared[0]['next_nodes'] == [new_id]
    assert prepared[0]['config']['updates'][0]['value_template'] == (
        f'{{{{node_outputs.{new_id}.result}}}}'
    )


def test_prepare_nodes_duplicate_id_keeps_first_reference_target():
    duplicated_id = 'duplicate-node'
    nodes = [
        {'id': duplicated_id, 'node_type': 'trigger_webhook', 'next_nodes': [], 'config': {}},
        {'id': duplicated_id, 'node_type': 'update_record', 'next_nodes': [], 'config': {}},
        {
            'id': str(uuid.uuid4()),
            'node_type': 'notify',
            'next_nodes': [duplicated_id],
            'config': {},
        },
    ]

    prepared, id_map = prepare_nodes_for_persistence(nodes)

    assert prepared[0]['id'] != prepared[1]['id']
    assert id_map[duplicated_id] == prepared[0]['id']
    assert prepared[2]['next_nodes'] == [prepared[0]['id']]


def test_remap_node_references_ignores_unknown_ids():
    old_id = str(uuid.uuid4())
    value = {
        'next_nodes': [old_id, 'unknown-node'],
        'text': f'{{{{node_outputs.{old_id}.result}}}}',
    }

    remapped = remap_node_references(value, {})

    assert remapped == value


def test_render_context_hides_runtime_internal_fields():
    from app.services.workflow_execution_engine import workflow_execution_engine

    instance = MagicMock()
    instance.context = {
        'visited_node_ids': ['node-1'],
        'depth': 2,
        'trigger_chain': ['workflow-1'],
        'node_outputs': {},
        'script_result': {'value': 42},
    }
    instance.trigger_record_id = None
    instance.to_dict.return_value = {}

    fake_workflow_model = MagicMock()
    fake_workflow_model.query.get.return_value = None
    with patch('app.services.workflow_execution_engine_group05.Workflow', fake_workflow_model):
        context = workflow_execution_engine._build_render_context(instance)

    assert 'visited_node_ids' not in context
    assert 'depth' not in context
    assert 'trigger_chain' not in context
    assert context['script_result'] == {'value': 42}
