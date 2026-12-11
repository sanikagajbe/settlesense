from pathlib import Path

import settlesense


def test_backend_package_is_importable_from_project_source() -> None:
    package_directory = Path(settlesense.__file__).resolve().parent

    assert package_directory.name == "settlesense"
    assert (package_directory / "__init__.py").is_file()
