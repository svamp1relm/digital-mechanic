from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from rag.build import DOCUMENT_SPECS

ENV_URL = "TASK_MATERIALS_URL"


class MaterialsError(RuntimeError):
    pass


def resolve_download_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not (host == "yadi.sk" or host.startswith("disk.yandex.")):
        return url
    api_url = (
        "https://cloud-api.yandex.net/v1/disk/public/resources/download?"
        + urlencode({"public_key": url})
    )
    request = Request(api_url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=60) as response:
        href = json.load(response).get("href")
    if not href:
        raise MaterialsError("Сервис хранилища не вернул ссылку на скачивание")
    return href


def download_archive(url: str, destination: Path) -> None:
    request = Request(
        resolve_download_url(url),
        headers={"User-Agent": "digital-mechanic-deploy/1.0"},
    )
    with urlopen(request, timeout=120) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def extract_zip(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            path = PurePosixPath(info.filename.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts:
                raise MaterialsError(f"Небезопасный путь в архиве: {path}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise MaterialsError(f"Символические ссылки в архиве запрещены: {path}")
        bundle.extractall(destination)


def find_one(root: Path, filename: str) -> Path:
    matches = sorted(path for path in root.rglob(filename) if path.is_file())
    if len(matches) != 1:
        raise MaterialsError(
            f"Ожидался ровно один файл {filename}, найдено: {len(matches)}"
        )
    return matches[0]


def install_archive(archive: Path, project_root: Path) -> list[Path]:
    with tempfile.TemporaryDirectory(dir=project_root) as temporary:
        extracted = Path(temporary) / "outer"
        extract_zip(archive, extracted)
        for index, nested in enumerate(sorted(extracted.rglob("*.zip"))):
            extract_zip(nested, Path(temporary) / f"nested-{index}")

        sources = {
            spec.filename: find_one(Path(temporary), spec.filename)
            for spec in DOCUMENT_SPECS
        }
        vehicles = find_one(Path(temporary), "vehicles.json")
        fault_types = find_one(Path(temporary), "fault_types.json")

        destinations = {
            filename: project_root / "data" / "manuals" / filename
            for filename in sources
        }
        destinations["data/vehicles.json"] = project_root / "data" / "vehicles.json"
        destinations["stubs/data/vehicles.json"] = (
            project_root / "stubs" / "data" / "vehicles.json"
        )
        destinations["stubs/data/fault_types.json"] = (
            project_root / "stubs" / "data" / "fault_types.json"
        )

        for filename, source in sources.items():
            target = destinations[filename]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        for key, source in (
            ("data/vehicles.json", vehicles),
            ("stubs/data/vehicles.json", vehicles),
            ("stubs/data/fault_types.json", fault_types),
        ):
            target = destinations[key]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        return sorted(destinations.values())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Загрузить PDF и данные заглушек из закрытых материалов задачи"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Корень проекта (по умолчанию определяется автоматически)",
    )
    args = parser.parse_args()
    url = os.environ.get(ENV_URL, "").strip()
    if not url:
        parser.error(f"задайте закрытую ссылку в переменной окружения {ENV_URL}")

    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        archive = Path(temporary) / "materials.zip"
        download_archive(url, archive)
        installed = install_archive(archive, root)
    for path in installed:
        print(path.relative_to(root))


if __name__ == "__main__":
    main()
