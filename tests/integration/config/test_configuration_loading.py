"""End-to-end configuration loading contract."""

from momentum_research_lab.config import load_config, research_configuration_hash


def test_profile_and_hash_load_together() -> None:
    config = load_config("configs/base.yaml", "configs/profiles/research.yaml", environment={})
    digest = research_configuration_hash(config)
    assert config.application.environment.value == "research"
    assert len(digest) == 64
    assert digest == digest.lower()
