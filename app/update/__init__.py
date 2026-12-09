"""
Updates of the SOGo database between versions

Each version of LIST_UPDATE_VERSIONS has a script update_MAJOR_MINOR.py in UPDATE_PACKAGE with a method update()

Rules for the scripts:
* only changes the startup check can see: new table, new column, column type;
* only add or widen (new table, nullable column or NOT NULL column with a default, longer type...),
  so that the previous version of SOGo still runs on a database updated or half-updated;
* each step must be safe to run twice: a failed script runs again entirely at the next start.
Anything else (drop, rename, narrow, data migration) is done manually by the administrator.
"""
from importlib import import_module

from packaging.version import Version

from app.utils.exceptions import AggravatedException
from app.utils.logger.logger import logger

# Versions which need an update of the database. Only major and minor versions, never a patch (6.1 OK, 6.1.5 KO)
LIST_UPDATE_VERSIONS: list[Version] = []

# Package holding the update scripts, changed by the tests to use their own scripts
UPDATE_PACKAGE = __name__


def _major_minor(version: Version) -> tuple[int, int]:
    """
    Return the part of a version which decides if an update applies. A pre-release of a version has
    the updates of this version (6.1.0rc1 needs update_6_1), which comparing whole versions would miss
    as 6.1.0rc1 < 6.1
    """
    return version.major, version.minor


def get_versions_to_update(stored_version: Version, current_version: Version) -> list[Version]:
    """
    Return the versions which need an update to go from the stored version to the current one, in order

    :param stored_version: Version stored in the database
    :type stored_version: Version
    :param current_version: Current version of SOGo
    :type current_version: Version
    :return: Versions to update, empty if there is not
    :rtype: list[Version]
    """
    return sorted(version for version in LIST_UPDATE_VERSIONS
                  if _major_minor(stored_version) < _major_minor(version) <= _major_minor(current_version))


def run_update(version: Version) -> None:
    """
    Execute the update script of a version

    :param version: Version of LIST_UPDATE_VERSIONS
    :type version: Version
    :raises AggravatedException: if the update failed, whatever the reason
    """
    try:
        import_module(f"{UPDATE_PACKAGE}.update_{version.major}_{version.minor}").update()
    except Exception as e:
        logger.error("Update of the database to version %s failed: %s", version, repr(e))
        raise AggravatedException(f"Update of the database to version {version} failed: {e}") from e
