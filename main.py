import os
import shutil
import zipfile
import subprocess
import json
from urllib.request import urlopen
import TkEasyGUI as eg
import requests  # pip install requests (ダウンロード用)

JAVA_DIR = r"C:\Java"
# バッチ類は C:\Java\Gbin に置く
BIN_DIR = os.path.join(JAVA_DIR, "Gbin")

def create_java_dir():
    if not os.path.exists(JAVA_DIR):
        os.makedirs(JAVA_DIR)
    # Gbin ディレクトリも作成（javan バッチ格納用）
    if not os.path.exists(BIN_DIR):
        os.makedirs(BIN_DIR)

def get_installed():
    create_java_dir()
    # Gbin（バッチ格納ディレクトリ）はインストール一覧に含めない
    skip_dir = os.path.basename(BIN_DIR)
    return [d for d in os.listdir(JAVA_DIR) if os.path.isdir(os.path.join(JAVA_DIR, d)) and d != skip_dir]

def is_major_version(version):
    try:
        int(version)
        return True
    except ValueError:
        return False

def get_download_url(provider, version, is_full=False):
    if provider == "Temurin":
        major = version.split('.')[0] if '.' in version else version
        if is_major_version(major):
            url = f"https://api.adoptium.net/v3/binary/latest/{major}/ga/windows/x64/jdk/hotspot/normal/eclipse"
        else:
            url = f"https://api.adoptium.net/v3/binary/version/jdk-{version}/windows/x64/jdk/hotspot/normal/eclipse"
        # Redirect to get actual URL
        try:
            # follow redirects to get the final download URL
            response = requests.get(url, allow_redirects=True, timeout=15)
            if response.status_code == 200:
                return response.url
        except Exception:
            # fallthrough to return None
            pass
    elif provider == "Azul":  # Azul Zulu
        major = version.split('.')[0] if '.' in version else version
        api_url = f"https://api.azul.com/metadata/v1/zulu/packages/?java_version={major}&os=windows&arch=x64&java_package_type=jdk&release_status=ga&availability_types=CA&page=1&page_size=100"
        if is_full:
            api_url += f"&archive_name_contains={version}"
        response = requests.get(api_url)
        if response.status_code == 200:
            data = response.json()
            for pkg in data:
                if pkg.get('latest', False) or (is_full and version in pkg['name']):
                    return pkg['download_url']
    elif provider == "OpenJDK":
        # OpenJDK のダウンロード元は https://jdk.java.net/ を使用する予定。
        # 当面は未実装のため None を返す（後で jdk.java.net を解析して対応する）。
        return None
    return None

def download_and_install(provider, version):
    is_full = '.' in version
    url = get_download_url(provider, version, is_full)
    if not url:
        eg.popup_error("ダウンロードURLが見つかりません。")
        return
    # dir_name: use plain major or full version with provider suffix
    dir_name = version if provider == "" else f"{version}-{provider.lower()}"
    target_dir = os.path.join(JAVA_DIR, dir_name)
    if os.path.exists(target_dir):
        if not eg.popup_yes_no(f"{dir_name} が存在します。上書きしますか？"):
            return
        shutil.rmtree(target_dir)
    os.makedirs(target_dir)
    zip_path = os.path.join(target_dir, "java.zip")
    with open(zip_path, 'wb') as f:
        f.write(requests.get(url).content)
    with zipfile.ZipFile(zip_path, 'r') as zip_ref:
        zip_ref.extractall(target_dir)
    os.remove(zip_path)
    # トップディレクトリを移動 (zip内トップを剥がす場合、必要に応じ調整)
    subdirs = [d for d in os.listdir(target_dir) if os.path.isdir(os.path.join(target_dir, d))]
    if len(subdirs) == 1:
        subdir_path = os.path.join(target_dir, subdirs[0])
        for item in os.listdir(subdir_path):
            shutil.move(os.path.join(subdir_path, item), target_dir)
        shutil.rmtree(subdir_path)
    eg.popup("インストール完了！")
    # 自動でメジャーバージョンの javan ラッパーを作成
    # メジャーのみ（例: 17）が指定された場合、または full でも major 部分が整数の場合、ラッパーを作る
    major = version.split('.')[0] if '.' in version else version
    if is_major_version(major):
        create_major_javan_wrapper(major, target_dir)
    # versions.json を最新化
    try:
        save_versions(scan_installed_versions())
    except Exception:
        pass

def update_major(version):
    if not is_major_version(version):
        eg.popup_error("メジャーバージョンのみアップデート可能です。")
        return
    provider = "Temurin"  # メジャーは Temurin を優先
    # versions.json を読み込んで既に同じメジャーかつ最新が入っているか判定
    versions = load_versions()
    current = versions.get(str(version)) if versions else None
    if current:
        # current は dict: {"dir": ..., "provider": ..., "full_version": ...}
        # 簡易判定: provider が空（Temurin風）かどうかは無視して、最新かを API で判定
        # here: try to get latest URL for major; if current full_version matches latest string, skip
        # 最新情報の取得は provider に依存するが、デフォルトは Temurin
        major = str(version)
        # Get Temurin latest download metadata url (no redirect) to fetch version info is complex,
        # so we'll attempt a best-effort: call Temurin API redirect and not re-download if folder already contains a java.exe
        target_dir = os.path.join(JAVA_DIR, current.get('dir'))
        java_bin = None
        if os.path.exists(target_dir):
            for root, dirs, files in os.walk(target_dir):
                if 'java.exe' in files:
                    java_bin = os.path.join(root, 'java.exe')
                    break
        if java_bin:
            # 既に java が存在するので確認ダイアログでスキップを促す
            if not eg.popup_yes_no(f"{version} は既にインストールされています。再インストールしますか？"):
                return
    download_and_install(provider, version)


VERSIONS_JSON = os.path.join(JAVA_DIR, 'versions.json')


def scan_installed_versions():
    """C:\\Java 配下を走査して各インストールの情報を収集する。
    出力は { major: {dir, provider, full_version}} の辞書。
    full_version は可能なら java -version の出力から抽出する。"""
    create_java_dir()
    result = {}
    for name in os.listdir(JAVA_DIR):
        path = os.path.join(JAVA_DIR, name)
        if not os.path.isdir(path):
            continue
        if os.path.abspath(path) == os.path.abspath(BIN_DIR):
            continue
        # name から provider を推測（例: '17-temurin' や '17-openjdk'）
        provider = ''
        dir_name = name
        if '-' in name:
            parts = name.split('-', 1)
            dir_name = parts[0]
            provider = parts[1]
        major = dir_name
        full_version = None
        # try to run java -version in the folder
        java_exe = None
        possible = os.path.join(path, 'bin', 'java.exe')
        if os.path.exists(possible):
            java_exe = possible
        else:
            for root, dirs, files in os.walk(path):
                if 'java.exe' in files:
                    java_exe = os.path.join(root, 'java.exe')
                    break
        if java_exe:
            try:
                proc = subprocess.run([java_exe, '-version'], capture_output=True, text=True, timeout=5)
                out = proc.stderr + '\n' + proc.stdout
                # 出力例: java version "17.0.4" 或いは openjdk version "17.0.1" など
                for line in out.splitlines():
                    if 'version' in line:
                        # quote 内を抽出
                        import re
                        m = re.search(r'"([0-9]+(\.[0-9]+)*)"', line)
                        if m:
                            full_version = m.group(1)
                            break
            except Exception:
                full_version = None

        result[str(major)] = {
            'dir': name,
            'provider': provider,
            'full_version': full_version
        }
    return result


def save_versions(data):
    try:
        with open(VERSIONS_JSON, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print('versions.json 保存エラー:', e)


def load_versions():
    try:
        if os.path.exists(VERSIONS_JSON):
            with open(VERSIONS_JSON, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        return None
    return None

def set_default(version):
    target_dir = os.path.join(JAVA_DIR, version)
    if not os.path.exists(target_dir):
        eg.popup_error("バージョンが見つかりません。")
        return
    bin_path = os.path.join(target_dir, "bin")
    if not os.path.exists(bin_path):
        # サブにbinを探す
        for root, dirs, files in os.walk(target_dir):
            if "bin" in dirs:
                bin_path = os.path.join(root, "bin")
                break
    subprocess.run(['setx', 'JAVA_HOME', target_dir])
    subprocess.run(['setx', 'PATH', f"%PATH%;{bin_path}"])
    eg.popup("JAVA_HOMEとPATHを設定しました。再起動で反映。")


def create_major_javan_wrapper(major, java_dir_path):
    """メジャーバージョン（例: '17'）に対する javan<major>.bat を作成する。
    java_dir_path はインストール先（トップ）を指す。
    ラッパーはそのディレクトリ内の java.exe を直接実行する。"""
    # 既に javan<major>.bat が存在する場合は上書きする
    wrapper_name = f"javan{major}.bat"
    wrapper_path = os.path.join(BIN_DIR, wrapper_name)
    # java.exe の候補パス: target_dir/bin/java.exe を優先、それ以外はサブディレクトリを探索
    java_abs = None
    possible = os.path.join(java_dir_path, 'bin', 'java.exe')
    if os.path.exists(possible):
        java_abs = os.path.abspath(possible)
    else:
        for root, dirs, files in os.walk(java_dir_path):
            if 'java.exe' in files:
                java_abs = os.path.abspath(os.path.join(root, 'java.exe'))
                break

    # Gbin ディレクトリを確実に作成
    os.makedirs(BIN_DIR, exist_ok=True)

    with open(wrapper_path, 'w', encoding='utf-8') as f:
        if java_abs and os.path.exists(java_abs):
            # 引数を java に渡して実行
            f.write(f'@echo off\n"{java_abs}" %*\n')
        else:
            # 実行できない場合はエラーメッセージ
            f.write('@echo off\necho Java 実行ファイルが見つかりません。\n')


def custom_install(version):
    folder = eg.popup_get_folder("Javaフォルダを選択")
    if not folder:
        return
    dir_name = f"{version}-custom"
    target_dir = os.path.join(JAVA_DIR, dir_name)
    if os.path.exists(target_dir):
        shutil.rmtree(target_dir)
    shutil.copytree(folder, target_dir)
    eg.popup("カスタムインストール完了！")
    # 指定がメジャーバージョン（例: '17'）なら javan ラッパーを作成
    if is_major_version(version):
        create_major_javan_wrapper(version, target_dir)
    # versions.json を更新
    try:
        save_versions(scan_installed_versions())
    except Exception:
        pass

# GUI
create_java_dir()
layout = [
    [eg.Text("インストール済みJava:")],
    [eg.Listbox(values=get_installed(), size=(50, 10), key="list")],
    [eg.Text("バージョン (例: 17 or 17.0.4):"), eg.Input(key="version")],
    [eg.Text("プロバイダー:"), eg.Combo(["Temurin", "OpenJDK", "Custom", ""], key="provider", default_value="")],
    [eg.Button("ダウンロード/インストール"), eg.Button("アップデート"), eg.Button("デフォルト設定"), eg.Button("スキャン"), eg.Button("編集")]
]

window = eg.Window("Java Manager", layout)

while True:
    event, values = window.read()
    if event in (eg.WINDOW_CLOSED, None):
        break
    selected = values["list"][0] if values["list"] else None
    version = values["version"].strip()
    provider = values["provider"]
    if event == "ダウンロード/インストール":
        if not version:
            eg.popup_error("バージョンを入力してください。")
            continue
        if provider == "Custom":
            custom_install(version)
        else:
            download_and_install(provider, version)
        window["list"].update(get_installed())
    elif event == "アップデート":
        if selected and is_major_version(selected):
            update_major(selected)
        else:
            eg.popup_error("メジャーバージョンを選択してください。")
    elif event == "デフォルト設定":
        if selected:
            set_default(selected)
        else:
            eg.popup_error("リストから選択してください。")
    elif event == "スキャン":
        try:
            data = scan_installed_versions()
            save_versions(data)
            window["list"].update(get_installed())
            eg.popup("スキャン完了。versions.json を更新しました。")
        except Exception as e:
            eg.popup_error(f"スキャン中にエラーが発生しました: {e}")
    elif event == "編集":
        if not selected:
            eg.popup_error("リストから編集するフォルダを選択してください。")
            continue
        try:
            def edit_version_info(selected_dir):
                # selected_dir はフォルダ名 (例: '17' または '17-temurin')
                versions = load_versions() or {}
                major = selected_dir.split('-')[0]
                entry = versions.get(str(major), {})
                # デフォルト値
                dir_val = entry.get('dir', selected_dir)
                provider_val = entry.get('provider', '')
                full_val = entry.get('full_version', '') if entry.get('full_version') else ''
                layout2 = [
                    [eg.Text('フォルダ:'), eg.Text(dir_val)],
                    [eg.Text('プロバイダー:'), eg.Combo(['Temurin', 'Azul', 'OpenJDK', 'Custom', ''], key='p', default_value=provider_val)],
                    [eg.Text('フルバージョン (任意):'), eg.Input(key='f', default_text=full_val)],
                    [eg.Button('保存'), eg.Button('キャンセル')]
                ]
                win2 = eg.Window(f"{dir_val} 情報編集", layout2)
                while True:
                    e2, v2 = win2.read()
                    if e2 in (eg.WINDOW_CLOSED, None, 'キャンセル'):
                        break
                    if e2 == '保存':
                        # 更新して保存
                        versions[str(major)] = {
                            'dir': dir_val,
                            'provider': v2.get('p', ''),
                            'full_version': v2.get('f') or None
                        }
                        save_versions(versions)
                        eg.popup('保存しました。')
                        break
                win2.close()

            edit_version_info(selected)
            window["list"].update(get_installed())
        except Exception as e:
            eg.popup_error(f"編集中にエラーが発生しました: {e}")

window.close()