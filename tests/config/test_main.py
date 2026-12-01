from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from unittest.mock import mock_open
from unittest.mock import patch

import pytest
import tomlkit
from pdf2zh_next.config.cli_env_model import CLIEnvSettingsModel
from pdf2zh_next.config.main import ConfigManager
from pdf2zh_next.config.main import MagicDefault
from pdf2zh_next.config.main import build_args_parser
from pdf2zh_next.config.translate_engine_model import (
    TERM_EXTRACTION_ENGINE_METADATA_MAP,
)
from pydantic import BaseModel
from pydantic import Field


class NestedModel(BaseModel):
    field1: str
    field2: int


class DuplicateModel(BaseModel):
    field1: str
    nested: NestedModel = Field(default_factory=NestedModel)


class TestBuildArgsParser:
    def test_basic_parser_creation(self):
        """Test basic parser creation"""
        parser, field_name2type = build_args_parser()
        assert parser is not None
        assert field_name2type is not None
        assert isinstance(field_name2type, dict)

    def test_duplicate_field_detection(self):
        """Test duplicate field detection"""
        with pytest.raises(ValueError, match="duplicate field name"):
            build_args_parser(settings_model=DuplicateModel)

    def test_field_types(self):
        """Test different field types are handled correctly"""
        parser, field_name2type = build_args_parser()

        # Check some known fields
        assert "config_file" in field_name2type
        assert "basic" in field_name2type
        assert "translation" in field_name2type

    def test_deepseek_thinking_mode_is_explicit_cli_value(self):
        """Test DeepSeek thinking mode can be selected from CLI."""
        parser, _ = build_args_parser()

        args = parser.parse_args(["--deepseek", "--deepseek-thinking-mode", "disabled"])

        assert args.deepseek is True
        assert args.deepseek_thinking_mode == "disabled"

    def test_term_deepseek_thinking_mode_is_explicit_cli_value(self):
        """Test DeepSeek thinking can be explicitly enabled from CLI."""
        parser, _ = build_args_parser()

        args = parser.parse_args(
            [
                "--term-deepseek-thinking-mode",
                "enabled",
                "--term-deepseek-reasoning-effort",
                "max",
            ]
        )

        assert args.term_deepseek_thinking_mode == "enabled"
        assert args.term_deepseek_reasoning_effort == "max"

    def test_deepseek_thinking_omitted_stays_magic_default(self):
        """Test omitted DeepSeek thinking mode does not override env/config."""
        parser, _ = build_args_parser()

        args = parser.parse_args(["--deepseek"])

        assert args.deepseek is True
        assert args.deepseek_thinking_mode is MagicDefault

class TestConfigManager:
    def test_singleton(self):
        """Test ConfigManager singleton pattern"""
        cm1 = ConfigManager()
        cm2 = ConfigManager()
        assert cm1 is cm2

    def test_parse_env_vars(self, monkeypatch: pytest.MonkeyPatch):
        """Test environment variable parsing"""
        # Set up test environment variables
        test_env = {
            "PDF2ZH_DEBUG": "true",
            "PDF2ZH_REPORT_INTERVAL": "0.5",
            "PDF2ZH_QPS": "10",
            "PDF2ZH_INPUT_FILES": '["test1.pdf", "test2.pdf"]',
            "PDF2ZH_INVALID_KEY": "value",  # Should be ignored
        }
        for key, value in test_env.items():
            monkeypatch.setenv(key, value)

        cm = ConfigManager()
        env_settings = cm.parse_env_vars()

        assert env_settings["basic"]["debug"] is True
        assert env_settings["report_interval"] == 0.5
        assert env_settings["translation"]["qps"] == 10
        assert "invalid_key" not in env_settings

    def test_convert_env_value(self):
        """Test environment variable value conversion"""
        cm = ConfigManager()

        # Test boolean conversion
        assert cm._convert_env_value("true", bool, None, ()) is True
        assert cm._convert_env_value("1", bool, None, ()) is True
        assert cm._convert_env_value("false", bool, None, ()) is False
        assert cm._convert_env_value("0", bool, None, ()) is False

        # Test numeric conversion
        assert cm._convert_env_value("42", int, None, ()) == 42
        assert cm._convert_env_value("3.14", float, None, ()) == 3.14

        # Test string passthrough
        assert cm._convert_env_value("test", str, None, ()) == "test"

        # Test invalid conversions
        with pytest.raises(ValueError):
            cm._convert_env_value("not_a_number", int, None, ())

    def test_deep_merge(self):
        """Test dictionary deep merge"""
        cm = ConfigManager()

        # Test basic merge
        target = {"a": 1, "b": 2}
        source = {"b": 3, "c": 4}
        result = cm._deep_merge(target, source)
        assert result == {"a": 1, "b": 3, "c": 4}

        # Test nested merge
        target = {"a": {"x": 1, "y": 2}, "b": 3}
        source = {"a": {"y": 3, "z": 4}, "c": 5}
        result = cm._deep_merge(target, source)
        assert result == {"a": {"x": 1, "y": 3, "z": 4}, "b": 3, "c": 5}

        # Test list merge
        target = {"a": [1, 2], "b": 3}
        source = {"a": [3, 4], "c": 5}
        result = cm._deep_merge(target, source)
        assert result == {"a": [1, 2, 3, 4], "b": 3, "c": 5}

    def test_merge_settings(self):
        """Test settings merge with priority"""
        cm = ConfigManager()

        cli_settings = {"debug": True, "qps": 10}
        env_settings = {"debug": False, "report_interval": 0.5}
        default_settings = {"debug": False, "qps": 5, "report_interval": 0.1}

        result = cm.merge_settings([cli_settings, env_settings, default_settings])

        # CLI settings should take precedence
        assert result["debug"] is True
        assert result["qps"] == 10
        # Env settings should take precedence over defaults
        assert result["report_interval"] == 0.5

    def test_deepseek_thinking_cli_omitted_preserves_env_true(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Test omitted DeepSeek thinking CLI mode preserves env precedence."""
        monkeypatch.setenv("PDF2ZH_DEEPSEEK_THINKING_MODE", "enabled")
        cm = ConfigManager()
        parser, _ = build_args_parser()
        args = parser.parse_args(["--deepseek"])
        cli_args = {
            k.replace("-", "_"): v
            for k, v in vars(args).items()
            if v is not MagicDefault
        }

        merged = cm.merge_settings(
            [cm.parse_dict_vars(dict_vars=cli_args), cm.parse_env_vars()]
        )

        assert merged["deepseek_detail"]["deepseek_thinking_mode"] == "enabled"

    def test_deepseek_thinking_cli_omitted_preserves_config_true(self):
        """Test omitted DeepSeek thinking CLI mode preserves config precedence."""
        cm = ConfigManager()
        parser, _ = build_args_parser()
        args = parser.parse_args(["--deepseek"])
        cli_args = {
            k.replace("-", "_"): v
            for k, v in vars(args).items()
            if v is not MagicDefault
        }
        config_args = {"deepseek_detail": {"deepseek_thinking_mode": "enabled"}}

        merged = cm.merge_settings([cm.parse_dict_vars(dict_vars=cli_args), config_args])

        assert merged["deepseek_detail"]["deepseek_thinking_mode"] == "enabled"

    def test_deepseek_thinking_cli_mode_overrides_config_mode(self):
        """Test DeepSeek CLI thinking mode uses normal precedence."""
        cm = ConfigManager()
        parser, _ = build_args_parser()
        args = parser.parse_args(
            [
                "--deepseek",
                "--deepseek-thinking-mode",
                "disabled",
                "--deepseek-reasoning-effort",
                "max",
            ]
        )
        cli_args = {
            k.replace("-", "_"): v
            for k, v in vars(args).items()
            if v is not MagicDefault
        }
        config_args = {
            "deepseek_detail": {
                "deepseek_thinking_mode": "enabled",
                "deepseek_reasoning_effort": "high",
            }
        }

        merged = cm.merge_settings([cm.parse_dict_vars(dict_vars=cli_args), config_args])

        assert merged["deepseek_detail"]["deepseek_thinking_mode"] == "disabled"
        assert merged["deepseek_detail"]["deepseek_reasoning_effort"] == "max"

    def test_term_deepseek_thinking_cli_mode_overrides_config_mode(self):
        """Test term DeepSeek CLI thinking mode uses normal precedence."""
        cm = ConfigManager()
        parser, _ = build_args_parser()
        args = parser.parse_args(
            [
                "--term-deepseek",
                "--term-deepseek-thinking-mode",
                "disabled",
                "--term-deepseek-reasoning-effort",
                "max",
            ]
        )
        cli_args = {
            k.replace("-", "_"): v
            for k, v in vars(args).items()
            if v is not MagicDefault
        }
        config_args = {
            "term_deepseek_detail": {
                "term_deepseek_thinking_mode": "enabled",
                "term_deepseek_reasoning_effort": "high",
            }
        }

        merged = cm.merge_settings([cm.parse_dict_vars(dict_vars=cli_args), config_args])

        assert merged["term_deepseek"] is True
        assert (
            merged["term_deepseek_detail"]["term_deepseek_thinking_mode"]
            == "disabled"
        )
        assert merged["term_deepseek_detail"]["term_deepseek_reasoning_effort"] == "max"

    @pytest.mark.parametrize("engine", ["deepseek", "term_deepseek"])
    @pytest.mark.parametrize(
        ("cli_effort", "env_effort", "file_effort"),
        [("low", "high", "max"), ("high", "max", "low"), ("max", "low", "high")],
    )
    def test_deepseek_reasoning_effort_settings_precedence(
        self, tmp_path, monkeypatch, engine, cli_effort, env_effort, file_effort
    ):
        cm = ConfigManager()
        parser, _ = build_args_parser()
        detail = f"{engine}_detail"
        field = f"{engine}_reasoning_effort"
        flag = "--" + field.replace("_", "-")
        config_file = tmp_path / "deepseek.toml"
        cm._write_toml_file(config_file, {detail: {field: file_effort}})
        monkeypatch.setenv(f"PDF2ZH_{field.upper()}", env_effort)

        explicit_args = parser.parse_args([flag, cli_effort])
        omitted_args = parser.parse_args([])
        assert getattr(explicit_args, field) == cli_effort
        assert getattr(omitted_args, field) is MagicDefault
        explicit_cli = cm.parse_dict_vars(
            dict_vars={field: getattr(explicit_args, field)}
        )
        omitted_cli = cm.parse_dict_vars(
            dict_vars={
                name: value
                for name, value in vars(omitted_args).items()
                if value is not MagicDefault
            }
        )

        file_only = cm.merge_settings([omitted_cli, cm._read_toml_file(config_file)])
        assert file_only[detail][field] == file_effort
        with_env = cm.merge_settings(
            [omitted_cli, cm.parse_env_vars(), cm._read_toml_file(config_file)]
        )
        assert with_env[detail][field] == env_effort
        with_cli = cm.merge_settings(
            [explicit_cli, cm.parse_env_vars(), cm._read_toml_file(config_file)]
        )
        assert with_cli[detail][field] == cli_effort

    def test_initialize_config(self, monkeypatch: pytest.MonkeyPatch):
        """Test complete configuration initialization"""
        # Set up environment variables
        monkeypatch.setenv("PDF2ZH_REPORT_INTERVAL", "0.5")
        monkeypatch.setenv("PDF2ZH_QPS", "10")

        # Create a ConfigManager instance
        cm = ConfigManager()

        # Mock command line arguments
        args = Namespace(
            debug=True,
            report_interval=MagicDefault,  # Should use env var
            qps=15,  # Should override env var
            google=True,
        )

        # Initialize configuration
        with patch("argparse.ArgumentParser.parse_args", return_value=args):
            config = cm.initialize_config()

        # Verify settings
        assert cm.settings.basic.debug is True
        assert cm.settings.translation.qps == 15  # CLI value should override env var
        assert cm.settings.report_interval == 0.5  # Should use env var
        assert cm.settings is not None

    @pytest.fixture
    def sample_toml_content(self) -> str:
        """Sample TOML configuration content"""
        return """
        debug = true
        report_interval = 0.5
        qps = 10
        """

    @pytest.fixture
    def temp_config_dir(self, tmp_path: Path) -> Path:
        """Create a temporary config directory"""
        config_dir = tmp_path / ".config" / "pdf2zh_next"
        config_dir.mkdir(parents=True)
        return config_dir

    def test_read_toml_file(self, sample_toml_content: str):
        """Test reading TOML configuration file"""
        cm = ConfigManager()

        # Test successful read
        with patch("pathlib.Path.open", mock_open(read_data=sample_toml_content)):
            config = cm._read_toml_file(Path("test.toml"))
            assert config["debug"] is True
            assert config["report_interval"] == 0.5
            assert config["qps"] == 10

        # Test file not found
        with patch("pathlib.Path.open", side_effect=FileNotFoundError):
            config = cm._read_toml_file(Path("nonexistent.toml"))
            assert config == {}

        # Test invalid TOML
        with patch("pathlib.Path.open", mock_open(read_data="invalid = toml [")):
            config = cm._read_toml_file(Path("invalid.toml"))
            assert config == {}

    def test_write_toml_file(self, temp_config_dir: Path):
        """Test writing TOML configuration file"""
        cm = ConfigManager()
        test_file = temp_config_dir / "test.toml"
        test_content = {"debug": True, "report_interval": 0.5}

        # Test successful write
        cm._write_toml_file(test_file, test_content)
        assert test_file.exists()

        # Verify content
        with test_file.open() as f:
            loaded_content = tomlkit.load(f)
            assert dict(loaded_content) == test_content

    def test_is_file_content_identical(self, sample_toml_content: str):
        """Test comparing file content with given content"""
        cm = ConfigManager()
        test_content = {"debug": True, "report_interval": 0.5, "qps": 10}

        # Test identical content
        with patch("pathlib.Path.open", mock_open(read_data=sample_toml_content)):
            assert cm._is_file_content_identical(Path("test.toml"), test_content)

        # Test different content
        different_content = {"debug": False, "report_interval": 1.0}
        assert not cm._is_file_content_identical(Path("test.toml"), different_content)

    def test_update_version_default_config(self, temp_config_dir: Path):
        """Test updating version default configuration file"""
        cm = ConfigManager()
        version_file = temp_config_dir / "version.default.toml"

        with (
            patch.object(ConfigManager, "_ensure_config_dir"),
            patch("pdf2zh_next.config.main.VERSION_DEFAULT_CONFIG_FILE", version_file),
        ):
            # First update should create the file
            cm._update_version_default_config()
            assert version_file.exists()

            # Test that calling update again doesn't raise errors
            # We can't reliably check for identical mtime due to platform differences
            # and the speed of test execution, so just verify it executes without errors
            cm._update_version_default_config()
            assert version_file.exists()  # File should still exist

    def test_config_file_priority(
        self, monkeypatch: pytest.MonkeyPatch, temp_config_dir: Path
    ):
        """Test configuration file priority order"""
        cm = ConfigManager()

        # Create test files
        user_config = temp_config_dir / "user.toml"
        default_config = temp_config_dir / "default.toml"

        # Set up test configurations
        user_config_content = {"basic": {"debug": True}, "translation": {"qps": 20}}
        default_config_content = {
            "basic": {"debug": True},
            "translation": {"qps": 20},
            "report_interval": 0.5,
        }

        with patch("pdf2zh_next.const.DEFAULT_CONFIG_FILE", default_config):
            # Write test configurations
            cm._write_toml_file(user_config, user_config_content)
            cm._write_toml_file(default_config, default_config_content)

            # Set up environment and CLI args
            monkeypatch.setenv("PDF2ZH_REPORT_INTERVAL", "1.0")
            args = Namespace(
                config_file=str(user_config),
                debug=MagicDefault,
                qps=MagicDefault,
                report_interval=MagicDefault,
            )
            cm.default_config_file_path = default_config
            # Initialize configuration
            with patch("argparse.ArgumentParser.parse_args", return_value=args):
                cm.initialize_config()

            # Verify priority: CLI > Env > User Config > Default Config
            assert cm.settings.basic.debug is True  # from user config
            assert cm.settings.translation.qps == 20  # from user config
            assert cm.settings.report_interval == 1.0  # from env var

    def test_ensure_config_dir(self, temp_config_dir: Path):
        """Test configuration directory creation"""
        cm = ConfigManager()
        test_dir = temp_config_dir / "subdir"

        with patch("pdf2zh_next.config.main.DEFAULT_CONFIG_DIR", test_dir):
            # Directory should not exist initially
            assert not test_dir.exists()

            # Create directory
            cm._ensure_config_dir()
            assert test_dir.exists()
            assert test_dir.is_dir()

            # Should not raise error when directory already exists
            cm._ensure_config_dir()
            assert test_dir.exists()

    def test_process_toml_content(self):
        """Test processing of TOML content with various data types and structures"""
        cm = ConfigManager()

        # Test basic types
        content = {
            "string": "value",
            "number": 42,
            "float": 3.14,
            "bool": True,
            "null_str": "null",
        }
        processed = cm._process_toml_content(content)
        assert processed["string"] == "value"
        assert processed["number"] == 42
        assert processed["float"] == 3.14
        assert processed["bool"] is True
        assert processed["null_str"] is None

        # Test nested structures
        nested_content = {
            "level1": {
                "level2": {"value": "null", "list": [1, 2, 3], "nested_null": "null"}
            }
        }
        processed = cm._process_toml_content(nested_content)
        assert processed["level1"]["level2"]["value"] is None
        assert processed["level1"]["level2"]["list"] == [1, 2, 3]
        assert processed["level1"]["level2"]["nested_null"] is None

    def test_complex_env_vars(self, monkeypatch: pytest.MonkeyPatch):
        """Test parsing of complex environment variables"""
        cm = ConfigManager()

        # Test basic types first
        monkeypatch.setenv("PDF2ZH_DEBUG", "true")
        monkeypatch.setenv("PDF2ZH_QPS", "20")
        env_settings = cm.parse_env_vars()
        assert "basic" in env_settings and "debug" in env_settings["basic"]
        assert env_settings["basic"]["debug"] is True
        assert env_settings["translation"]["qps"] == 20

        # Test optional types
        monkeypatch.setenv("PDF2ZH_REPORT_INTERVAL", "0.5")
        env_settings = cm.parse_env_vars()
        assert env_settings["report_interval"] == 0.5

    def test_get_default_config(self):
        """Test default configuration generation"""
        cm = ConfigManager()
        default_config = cm._get_default_config()

        # Verify basic structure
        assert isinstance(default_config, dict)

        # Verify input_files is converted to list
        input_files_key = [
            k for k in default_config.keys() if k.endswith("input_files")
        ]
        if input_files_key:
            assert isinstance(default_config[input_files_key[0]], list)

        # Verify essential configuration fields
        assert "basic" in default_config and "debug" in default_config["basic"]
        assert (
            "translation" in default_config and "qps" in default_config["translation"]
        )
        assert isinstance(default_config["basic"]["debug"], bool)
        assert isinstance(default_config["translation"]["qps"], int | float)
        assert "deepseek_thinking_mode" in default_config["deepseek_detail"]
        assert default_config["deepseek_detail"]["deepseek_reasoning_effort"] is None
        assert (
            default_config["deepseek_detail"]["deepseek_thinking_mode"]
            == "disabled"
        )
        assert "term_deepseek_thinking_mode" in default_config["term_deepseek_detail"]
        assert (
            default_config["term_deepseek_detail"]["term_deepseek_reasoning_effort"]
            is None
        )
        assert (
            default_config["term_deepseek_detail"]["term_deepseek_thinking_mode"]
            == "disabled"
        )

    def test_settings_not_initialized(self):
        """Test accessing settings before initialization"""
        cm = ConfigManager()
        cm._settings = None  # Force settings to be None
        with pytest.raises(RuntimeError, match="Settings not initialized"):
            _ = cm.settings

    def test_initialize_config_with_invalid_file(self, monkeypatch: pytest.MonkeyPatch):
        """Test initialization with invalid config file"""
        cm = ConfigManager()

        # Create args with non-existent config file
        args = Namespace(
            config_file="nonexistent.toml",
            debug=MagicDefault,
            report_interval=MagicDefault,
        )

        # Mock command line arguments
        with patch("argparse.ArgumentParser.parse_args", return_value=args):
            # Should not raise exception, should use default values
            cm.initialize_config()
            assert cm.settings is not None

    def test_initialize_config_with_invalid_toml(self, temp_config_dir: Path):
        """Test initialization with invalid TOML content"""
        cm = ConfigManager()
        invalid_config = temp_config_dir / "invalid.toml"

        # Create invalid TOML file
        invalid_config.write_text("invalid = toml [ content")

        args = Namespace(
            config_file=str(invalid_config),
            debug=MagicDefault,
            report_interval=MagicDefault,
        )

        # Mock command line arguments
        with patch("argparse.ArgumentParser.parse_args", return_value=args):
            # Should not raise exception, should use default values
            cm.initialize_config()
            assert cm.settings is not None

    def test_nested_config_priority(self, monkeypatch: pytest.MonkeyPatch):
        """Test priority handling with nested configurations"""
        cm = ConfigManager()

        # Set up nested configurations at different levels
        cli_args = {"translation": {"model": "gpt-4", "temperature": 0.8}}

        env_vars = {
            "translation": {"model": "gpt-3.5", "temperature": 0.7, "max_tokens": 1000}
        }

        default_config = {
            "translation": {
                "model": "gpt-3",
                "temperature": 0.5,
                "max_tokens": 500,
                "timeout": 30,
            }
        }

        # Test merging with priority
        result = cm.merge_settings([cli_args, env_vars, default_config])

        # CLI values should take precedence
        assert result["translation"]["model"] == "gpt-4"
        assert result["translation"]["temperature"] == 0.8

        # Env vars should take precedence over defaults
        assert result["translation"]["max_tokens"] == 1000

        # Default values should be preserved if not overridden
        assert result["translation"]["timeout"] == 30

    def test_parse_cli_args(self):
        """Test command line argument parsing"""
        cm = ConfigManager()

        # Test with basic argument types
        test_args = [
            "--debug",
            "--qps",
            "20",
            "--report-interval",
            "0.5",
            "file1.pdf",  # Single file for now
        ]

        with patch("sys.argv", ["script.py"] + test_args):
            cm.parse_cli_args()

            assert cm.settings.basic.debug is True
            assert cm.settings.translation.qps == 20
            assert cm.settings.report_interval == 0.5
            # input_files should be empty set by default
            assert isinstance(cm.settings.basic.input_files, set)
            assert len(cm.settings.basic.input_files) == 1

        # Test with input files
        test_args_with_files = ["--debug", "file1.pdf", "file2.pdf"]

        with patch("sys.argv", ["script.py"] + test_args_with_files):
            cm.parse_cli_args()
            assert isinstance(cm.settings.basic.input_files, set)
            assert "file1.pdf" in cm.settings.basic.input_files
            assert "file2.pdf" in cm.settings.basic.input_files

    def test_end_to_end_config(
        self, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Test end-to-end configuration with all sources"""
        cm = ConfigManager()

        # Create test config file
        config_file = temp_config_dir / "test_config.toml"
        test_input_pdf = temp_config_dir / "test.pdf"
        with test_input_pdf.open("w") as f:
            f.write("1")
        config_content = """
        [basic]
        debug = false
        
        [translation]
        model = "gpt-3"
        qps = 5
        """
        config_file.write_text(config_content)

        # Set environment variables
        monkeypatch.setenv("PDF2ZH_QPS", "10")
        monkeypatch.setenv("PDF2ZH_REPORT_INTERVAL", "1.0")

        # Create CLI arguments
        args = Namespace(
            config_file=str(config_file),
            debug=True,  # Should override config file
            qps=MagicDefault,  # Should use env var
            report_interval=MagicDefault,  # Should use env var
            input_files={test_input_pdf.as_posix()},  # Add a test file
        )

        # Initialize with all sources
        with patch("argparse.ArgumentParser.parse_args", return_value=args):
            cm.initialize_config()

            # Verify priority order
            assert cm.settings.basic.debug is True  # From CLI
            assert cm.settings.translation.qps == 10  # From env var
            assert cm.settings.report_interval == 1.0  # From env var
            assert (
                test_input_pdf.as_posix() in cm.settings.basic.input_files
            )  # From CLI args

    def test_file_system_operations(self, temp_config_dir: Path):
        """Test actual file system operations"""
        cm = ConfigManager()

        # Test directory creation
        test_dir = temp_config_dir / "new_config_dir"
        with patch("pdf2zh_next.config.main.DEFAULT_CONFIG_DIR", test_dir):
            cm._ensure_config_dir()
            assert test_dir.exists()
            assert test_dir.is_dir()

        # Test file writing and reading
        test_file = test_dir / "test.toml"
        test_content = {"basic": {"debug": True}, "translation": {"qps": 15}}

        # Write file
        cm._write_toml_file(test_file, test_content)
        assert test_file.exists()

        # Read and verify content
        read_content = cm._read_toml_file(test_file)
        assert read_content["basic"]["debug"] is True
        assert read_content["translation"]["qps"] == 15

    def test_deepseek_all_config_sources_omitted_default_to_disabled(self):
        """The model default is applied only after omitted sources are merged."""
        cm = ConfigManager()
        merged = cm.merge_settings([{}, {}, {"deepseek": True}])

        cli_settings = CLIEnvSettingsModel(**merged)
        assert cli_settings.deepseek_detail.deepseek_thinking_mode == "disabled"
        settings = cli_settings.to_settings_model()
        settings.translate_engine_settings.deepseek_api_key = "dummy-key"
        settings.validate_settings()

        assert settings.translate_engine_settings._openai_extra_body == {
            "thinking": {"type": "disabled"}
        }
        assert settings.translate_engine_settings.openai_reasoning_effort is None

    def test_deepseek_env_overrides_file_and_cli_overrides_env(self):
        cm = ConfigManager()
        file_settings = {
            "deepseek": True,
            "deepseek_detail": {"deepseek_thinking_mode": None},
        }
        env_settings = {
            "deepseek_detail": {"deepseek_thinking_mode": "enabled"}
        }
        cli_settings = {
            "deepseek_detail": {"deepseek_thinking_mode": "disabled"}
        }

        env_merged = cm.merge_settings([env_settings, file_settings])
        assert env_merged["deepseek_detail"]["deepseek_thinking_mode"] == "enabled"

        cli_merged = cm.merge_settings([cli_settings, env_settings, file_settings])
        assert cli_merged["deepseek_detail"]["deepseek_thinking_mode"] == "disabled"

    def test_deepseek_toml_null_round_trip_and_override(
        self, temp_config_dir: Path
    ):
        cm = ConfigManager()
        config_file = temp_config_dir / "deepseek-null.toml"
        original = {
            "deepseek": True,
            "deepseek_detail": {
                "deepseek_api_key": "dummy-key",
                "deepseek_thinking_mode": None,
                "deepseek_reasoning_effort": "max",
            },
        }
        cm._write_toml_file(config_file, original)

        loaded = cm._read_toml_file(config_file)
        assert loaded["deepseek_detail"]["deepseek_thinking_mode"] is None
        assert cm._read_toml_file(config_file) == original

        settings = CLIEnvSettingsModel(**loaded).to_settings_model()
        assert settings.translate_engine_settings.deepseek_thinking_mode is None
        settings.validate_settings()
        assert settings.translate_engine_settings._openai_extra_body == {
            "thinking": {"type": "disabled"}
        }
        assert settings.translate_engine_settings.openai_reasoning_effort is None

        overridden = cm.merge_settings(
            [
                {"deepseek_detail": {"deepseek_thinking_mode": "enabled"}},
                loaded,
            ]
        )
        enabled = CLIEnvSettingsModel(**overridden).to_settings_model()
        enabled.validate_settings()
        assert enabled.translate_engine_settings._openai_extra_body == {
            "thinking": {"type": "enabled"}
        }
        assert enabled.translate_engine_settings.openai_reasoning_effort == "max"
        assert cm._read_toml_file(config_file)["deepseek_detail"][
            "deepseek_thinking_mode"
        ] is None

    def test_deepseek_toml_missing_field_gets_disabled_default(
        self, temp_config_dir: Path
    ):
        cm = ConfigManager()
        config_file = temp_config_dir / "deepseek-missing.toml"
        cm._write_toml_file(
            config_file,
            {"deepseek": True, "deepseek_detail": {"deepseek_api_key": "dummy-key"}},
        )

        loaded = cm._read_toml_file(config_file)
        assert "deepseek_thinking_mode" not in loaded["deepseek_detail"]
        cli_settings = CLIEnvSettingsModel(**loaded)
        assert cli_settings.deepseek_detail.deepseek_thinking_mode == "disabled"
        settings = cli_settings.to_settings_model()
        settings.validate_settings()
        assert settings.translate_engine_settings._openai_extra_body == {
            "thinking": {"type": "disabled"}
        }

    @pytest.mark.parametrize(
        ("mode", "expected_type"),
        [("enabled", "enabled"), (None, "disabled")],
    )
    def test_term_deepseek_explicit_modes_convert_to_base_settings(
        self, mode, expected_type
    ):
        term_model = TERM_EXTRACTION_ENGINE_METADATA_MAP[
            "DeepSeek"
        ].term_setting_model_type
        term_settings = term_model(
            term_deepseek_api_key="dummy-key",
            term_deepseek_thinking_mode=mode,
            term_deepseek_reasoning_effort="max",
        )
        base = term_settings.to_base_settings()

        assert base.deepseek_thinking_mode == mode
        transformed = base.transform()
        assert transformed._openai_extra_body == {
            "thinking": {"type": expected_type}
        }
        if mode == "enabled":
            assert transformed.openai_reasoning_effort == "max"
        else:
            assert transformed.openai_reasoning_effort is None

    def test_term_deepseek_omitted_mode_inherits_disabled_default(self):
        term_model = TERM_EXTRACTION_ENGINE_METADATA_MAP[
            "DeepSeek"
        ].term_setting_model_type
        term_settings = term_model(term_deepseek_api_key="dummy-key")

        assert term_settings.term_deepseek_thinking_mode == "disabled"
        base = term_settings.to_base_settings()
        assert base.deepseek_thinking_mode == "disabled"
        assert base.transform()._openai_extra_body == {
            "thinking": {"type": "disabled"}
        }

    def test_merge_settings_translation_engine_priority(self):
        """Higher priority config should determine translation engine"""
        cm = ConfigManager()

        cli_args = {
            "google": True,
        }
        env_vars = {
            "bing": True,
        }
        default_config = {
            "openai": True,
        }

        result = cm.merge_settings([cli_args, env_vars, default_config])

        # Only the highest-priority engine (from CLI) should be enabled
        assert result.get("google") is True
        assert result.get("bing") is not True
        assert result.get("openai") is not True

    def test_merge_settings_term_engine_priority(self):
        """Higher priority config should determine term translation engine"""
        cm = ConfigManager()

        cli_args = {
            "term_openai": True,
        }
        env_vars = {
            "term_deepseek": True,
        }
        default_config = {
            "term_ollama": True,
        }

        result = cm.merge_settings([cli_args, env_vars, default_config])

        # Only the highest-priority term engine (from CLI) should be enabled
        assert result.get("term_openai") is True
        assert result.get("term_deepseek") is not True
        assert result.get("term_ollama") is not True

    def test_merge_settings_translation_and_term_engine_independence(self):
        """Translation and term engines should be chosen independently"""
        cm = ConfigManager()

        # CLI selects translation engine only
        cli_args = {
            "google": True,
        }
        # Env selects term engine only
        env_vars = {
            "term_openai": True,
        }
        # Default config selects different engines
        default_config = {
            "openai": True,
            "term_deepseek": True,
        }

        result = cm.merge_settings([cli_args, env_vars, default_config])

        # Translation engine should come from CLI
        assert result.get("google") is True
        assert result.get("openai") is not True

        # Term engine should come from env
        assert result.get("term_openai") is True
        assert result.get("term_deepseek") is not True
