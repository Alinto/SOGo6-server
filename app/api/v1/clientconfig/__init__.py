from flask_smorest import Blueprint

from .ApiClientConfig import blp as clientconfig_blueprint

clientconfig_apis: list[Blueprint] = [clientconfig_blueprint]
