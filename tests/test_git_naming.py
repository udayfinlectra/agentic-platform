import pytest

from governance.git_naming import (
    GitRules,
    base_branch,
    pr_target,
    slugify,
    subagent_branch,
    task_branch,
    topic_branch,
    validate_branch,
    work_slug,
)

RULES = GitRules.load()


@pytest.mark.parametrize("text,expected", [
    ("Leave approval e-mail (v2)!", "leave-approval-e-mail-v2"),
    ("  Login 500 ERROR  ", "login-500-error"),
    ("Café façade", "cafe-facade"),
])
def test_slugify(text, expected):
    assert slugify(text) == expected


def test_slugify_trims_on_a_word_boundary():
    slug = slugify("a very long feature name that keeps going well beyond forty characters", 40)
    assert len(slug) <= 40 and not slug.endswith("-")


@pytest.mark.parametrize("work_type,name,expected", [
    ("new_development", "anything", "feature/initial-setup"),
    ("enhancement", "Leave approval email", "feature/leave-approval-email"),
    ("bug_fix", "Leave balance negative", "bug_fix/leave-balance-negative"),
    ("hot_fix", "Login 500 error", "hot_fix/login-500-error"),
    ("infra", "Initial local environment", "infra/initial-local-environment"),
    ("cicd", "Initial pipelines", "cicd/initial-pipelines"),
])
def test_topic_branches(work_type, name, expected):
    branch = topic_branch(RULES, work_type, name)
    assert branch == expected and validate_branch(RULES, branch) == []


def test_task_and_subagent_branches():
    topic = "feature/leave-approval-email"
    assert task_branch(RULES, topic, "be-leave") == "feature/leave-approval-email--be-leave"
    assert subagent_branch(RULES, topic, "a05-backend", "db-migrations") == "feature/leave-approval-email--a05-db-migrations"
    assert validate_branch(RULES, subagent_branch(RULES, topic, "a05-backend", "db-migrations")) == []


def test_base_and_pr_targets():
    assert (base_branch(RULES, "hot_fix"), pr_target(RULES, "hot_fix")) == ("main", "main")
    assert (base_branch(RULES, "enhancement"), pr_target(RULES, "enhancement")) == ("development", "development")


@pytest.mark.parametrize("bad", ["feature/Leave", "fix/x", "feature/a/b", "feature/" + "x" * 41, "feature/ok--", "feature/a_b"])
def test_invalid_branches_are_rejected(bad):
    assert validate_branch(RULES, bad)


def test_long_lived_branches_are_valid_and_work_slug():
    assert validate_branch(RULES, "main") == [] and validate_branch(RULES, "development") == []
    assert work_slug("feature/leave-approval-email") == "feature-leave-approval-email"


def test_unknown_work_type():
    with pytest.raises(ValueError):
        topic_branch(RULES, "chore", "x")
