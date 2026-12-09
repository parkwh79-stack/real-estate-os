"""Integer arithmetic for the evidenced, per-unit sale-price cost breakdown."""


def sum_sale_price_components_krw(
    land_cost: int,
    above_ground_basic_cost: int,
    below_ground_basic_cost: int,
    construction_add_ons: int,
) -> int:
    return land_cost + above_ground_basic_cost + below_ground_basic_cost + construction_add_ons
