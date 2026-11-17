"""behavioural learning tables and contact topic policy

Revision ID: ce0ecbc2cd7e
Revises: 8da983278d91
Create Date: 2026-11-17 04:05:36.101613

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# Autogenerate renders ARIA's pgvector column as src.models.EmbeddingColumn(),
# so the module must be importable from every migration.
import src.models  # noqa: F401


# revision identifiers, used by Alembic.
revision: str = 'ce0ecbc2cd7e'
down_revision: Union[str, Sequence[str], None] = '8da983278d91'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Bring the database up to what the code has assumed since September.

    Eight tables and four `contacts` columns were added to the models with no
    migration. The test suite builds its schema from the models on SQLite, so
    it stayed green while every query touching `contacts` on the real Postgres
    failed with UndefinedColumnError - which is every WhatsApp code path.

    Purely additive: nothing is dropped or altered.
    """
    op.create_table('behavioral_habits',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('habit_type', sa.String(length=60), nullable=False),
    sa.Column('scope_type', sa.String(length=40), nullable=False),
    sa.Column('scope_value', sa.String(length=120), nullable=False),
    sa.Column('count', sa.Integer(), nullable=False),
    sa.Column('recent_count', sa.Integer(), nullable=False),
    sa.Column('recency_weight', sa.Float(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('last_observed_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_behavioral_habits_habit_type'), 'behavioral_habits', ['habit_type'], unique=False)
    op.create_index(op.f('ix_behavioral_habits_scope_type'), 'behavioral_habits', ['scope_type'], unique=False)
    op.create_index(op.f('ix_behavioral_habits_scope_value'), 'behavioral_habits', ['scope_value'], unique=False)
    op.create_table('personal_tastes',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('item', sa.String(length=120), nullable=False),
    sa.Column('affinity', sa.Float(), nullable=False),
    sa.Column('evidence_count', sa.Integer(), nullable=False),
    sa.Column('positive_evidence', sa.Integer(), nullable=False),
    sa.Column('negative_evidence', sa.Integer(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('scope', sa.String(length=60), nullable=False),
    sa.Column('source', sa.String(length=40), nullable=False),
    sa.Column('context_notes', sa.Text(), nullable=False),
    sa.Column('last_observed_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_personal_tastes_category'), 'personal_tastes', ['category'], unique=False)
    op.create_index(op.f('ix_personal_tastes_item'), 'personal_tastes', ['item'], unique=False)
    op.create_table('personality_versions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('version', sa.String(length=30), nullable=False),
    sa.Column('changes_summary', sa.Text(), nullable=False),
    sa.Column('benchmark_score', sa.Float(), nullable=False),
    sa.Column('evidence_count', sa.Integer(), nullable=False),
    sa.Column('source', sa.String(length=40), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('state_snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('version')
    )
    op.create_table('behavioral_observations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('message_id', sa.String(length=36), nullable=True),
    sa.Column('action_type', sa.String(length=40), nullable=False),
    sa.Column('intent', sa.String(length=60), nullable=False),
    sa.Column('response_time_seconds', sa.Float(), nullable=False),
    sa.Column('question_present', sa.Boolean(), nullable=False),
    sa.Column('topic_shifted', sa.Boolean(), nullable=False),
    sa.Column('split_count', sa.Integer(), nullable=False),
    sa.Column('emoji_count', sa.Integer(), nullable=False),
    sa.Column('sticker_present', sa.Boolean(), nullable=False),
    sa.Column('language_used', sa.String(length=40), nullable=False),
    sa.Column('context_topic', sa.String(length=120), nullable=False),
    sa.Column('relationship', sa.String(length=40), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_behavioral_observations_action_type'), 'behavioral_observations', ['action_type'], unique=False)
    op.create_index(op.f('ix_behavioral_observations_contact_id'), 'behavioral_observations', ['contact_id'], unique=False)
    op.create_table('conversation_states',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('current_topic', sa.String(length=120), nullable=False),
    sa.Column('previous_topics', sa.JSON(), nullable=False),
    sa.Column('momentum', sa.String(length=30), nullable=False),
    sa.Column('turn_count', sa.Integer(), nullable=False),
    sa.Column('last_speaker', sa.String(length=20), nullable=False),
    sa.Column('last_message_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('emotional_context', sa.String(length=40), nullable=False),
    sa.Column('context_notes', sa.Text(), nullable=False),
    sa.Column('recent_unanswered_questions', sa.JSON(), nullable=False),
    sa.Column('shared_topics', sa.JSON(), nullable=False),
    sa.Column('promises', sa.JSON(), nullable=False),
    sa.Column('planned_events', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_conversation_states_contact_id'), 'conversation_states', ['contact_id'], unique=True)
    op.create_table('negative_preferences',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('directive', sa.Text(), nullable=False),
    sa.Column('scope_type', sa.String(length=40), nullable=False),
    sa.Column('scope_value', sa.String(length=120), nullable=False),
    sa.Column('situation', sa.String(length=120), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=True),
    sa.Column('weight', sa.Float(), nullable=False),
    sa.Column('source', sa.String(length=40), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_negative_preferences_category'), 'negative_preferences', ['category'], unique=False)
    op.create_index(op.f('ix_negative_preferences_contact_id'), 'negative_preferences', ['contact_id'], unique=False)
    op.create_index(op.f('ix_negative_preferences_scope_type'), 'negative_preferences', ['scope_type'], unique=False)
    op.create_index(op.f('ix_negative_preferences_scope_value'), 'negative_preferences', ['scope_value'], unique=False)
    op.create_table('open_conversation_loops',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('topic', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('trigger_context', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('expected_followup_after', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_open_conversation_loops_contact_id'), 'open_conversation_loops', ['contact_id'], unique=False)
    op.create_index(op.f('ix_open_conversation_loops_status'), 'open_conversation_loops', ['status'], unique=False)
    op.create_table('shadow_evaluations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('contact_id', sa.String(length=36), nullable=False),
    sa.Column('inbound_message_id', sa.String(length=36), nullable=True),
    sa.Column('predicted_action', sa.String(length=40), nullable=False),
    sa.Column('actual_action', sa.String(length=40), nullable=False),
    sa.Column('candidate_reply', sa.Text(), nullable=False),
    sa.Column('actual_user_reply', sa.Text(), nullable=False),
    sa.Column('divergence_score', sa.Float(), nullable=False),
    sa.Column('action_divergence', sa.Float(), nullable=False),
    sa.Column('style_divergence', sa.Float(), nullable=False),
    sa.Column('language_divergence', sa.Float(), nullable=False),
    sa.Column('topic_divergence', sa.Float(), nullable=False),
    sa.Column('tone_divergence', sa.Float(), nullable=False),
    sa.Column('code_switch_divergence', sa.Float(), nullable=False),
    sa.Column('length_divergence', sa.Float(), nullable=False),
    sa.Column('emoji_divergence', sa.Float(), nullable=False),
    sa.Column('question_divergence', sa.Float(), nullable=False),
    sa.Column('structure_divergence', sa.Float(), nullable=False),
    sa.Column('counterfactual_learning_applied', sa.Boolean(), nullable=False),
    sa.Column('divergence_reasons', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_shadow_evaluations_contact_id'), 'shadow_evaluations', ['contact_id'], unique=False)
    # Adjusted from autogenerate, which proposed these as NOT NULL with no
    # default. `contacts` has rows, so Postgres would have refused the first
    # one and rolled the whole migration back. The server defaults mirror the
    # model's Python defaults: no topic restrictions, language decided per
    # message. An empty restricted list is the safe reading for a contact that
    # predates the column - it adds no permission, because autonomy is still
    # gated by `autonomy_enabled` and `allowed_actions`.
    op.add_column('contacts', sa.Column('allowed_topics', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column('contacts', sa.Column('restricted_topics', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column('contacts', sa.Column('language_preference', sa.String(length=30), nullable=False, server_default='auto'))
    op.add_column('contacts', sa.Column('last_reviewed_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_column('contacts', 'last_reviewed_at')
    op.drop_column('contacts', 'language_preference')
    op.drop_column('contacts', 'restricted_topics')
    op.drop_column('contacts', 'allowed_topics')
    op.drop_index(op.f('ix_shadow_evaluations_contact_id'), table_name='shadow_evaluations')
    op.drop_table('shadow_evaluations')
    op.drop_index(op.f('ix_open_conversation_loops_status'), table_name='open_conversation_loops')
    op.drop_index(op.f('ix_open_conversation_loops_contact_id'), table_name='open_conversation_loops')
    op.drop_table('open_conversation_loops')
    op.drop_index(op.f('ix_negative_preferences_scope_value'), table_name='negative_preferences')
    op.drop_index(op.f('ix_negative_preferences_scope_type'), table_name='negative_preferences')
    op.drop_index(op.f('ix_negative_preferences_contact_id'), table_name='negative_preferences')
    op.drop_index(op.f('ix_negative_preferences_category'), table_name='negative_preferences')
    op.drop_table('negative_preferences')
    op.drop_index(op.f('ix_conversation_states_contact_id'), table_name='conversation_states')
    op.drop_table('conversation_states')
    op.drop_index(op.f('ix_behavioral_observations_contact_id'), table_name='behavioral_observations')
    op.drop_index(op.f('ix_behavioral_observations_action_type'), table_name='behavioral_observations')
    op.drop_table('behavioral_observations')
    op.drop_table('personality_versions')
    op.drop_index(op.f('ix_personal_tastes_item'), table_name='personal_tastes')
    op.drop_index(op.f('ix_personal_tastes_category'), table_name='personal_tastes')
    op.drop_table('personal_tastes')
    op.drop_index(op.f('ix_behavioral_habits_scope_value'), table_name='behavioral_habits')
    op.drop_index(op.f('ix_behavioral_habits_scope_type'), table_name='behavioral_habits')
    op.drop_index(op.f('ix_behavioral_habits_habit_type'), table_name='behavioral_habits')
    op.drop_table('behavioral_habits')
    # ### end Alembic commands ###
