from decimal import Decimal, InvalidOperation
from datetime import date, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, session
from psycopg.errors import UniqueViolation
from config import Config
from werkzeug.security import generate_password_hash, check_password_hash
from database import get_db_connection
from functools import wraps
import os
import uuid
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config.from_object(Config)

# Product image upload settings
app.config["PRODUCT_UPLOAD_FOLDER"] = os.path.join(
    app.root_path,
    "static",
    "images",
    "products"
)

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB

ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

# =====================================
# PRODUCT IMAGE HELPERS
# =====================================

def save_product_image(image_file):

    if not image_file or not image_file.filename:
        return None

    original_filename = secure_filename(image_file.filename)

    if "." not in original_filename:
        raise ValueError("Invalid image filename.")

    extension = original_filename.rsplit(".", 1)[1].lower()

    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError(
            "Only PNG, JPG, JPEG and WEBP images are allowed."
        )

    upload_folder = app.config["PRODUCT_UPLOAD_FOLDER"]

    os.makedirs(upload_folder, exist_ok=True)

    new_filename = f"{uuid.uuid4().hex}.{extension}"

    image_path = os.path.join(upload_folder, new_filename)

    image_file.save(image_path)

    return new_filename


def delete_product_image(filename):

    if not filename:
        return

    # Prevent deleting files outside the product image folder
    if os.path.basename(filename) != filename:
        return

    image_path = os.path.join(
        app.config["PRODUCT_UPLOAD_FOLDER"],
        filename
    )

    if os.path.isfile(image_path):
        os.remove(image_path)

def login_required(view_function):

    @wraps(view_function)
    def wrapped_view(*args, **kwargs):

        if not session.get("user_id"):
            flash("Please log in to access this page.", "error")
            return redirect(url_for("login"))

        return view_function(*args, **kwargs)

    return wrapped_view


def role_required(*allowed_roles):

    def decorator(view_function):

        @wraps(view_function)
        def wrapped_view(*args, **kwargs):

            if not session.get("user_id"):
                flash("Please log in to access this page.", "error")
                return redirect(url_for("login"))

            if session.get("role") not in allowed_roles:
                flash("You do not have permission to access this page.", "error")
                return redirect(url_for("dashboard"))

            return view_function(*args, **kwargs)

        return wrapped_view

    return decorator


@app.before_request
def require_login():

    # Allow access to login, administrator setup, and static files
    if request.endpoint in ("login", "setup_admin", "static"):
        return

    # Require authentication for every other route
    if not session.get("user_id"):
        flash("Please log in to access BeanTrack.", "error")
        return redirect(url_for("login"))


# =====================================
# AUTHENTICATION AND ROLE ACCESS CONTROL
# =====================================

# Routes Staff members are allowed to access
STAFF_ALLOWED_ENDPOINTS = {
    "dashboard",

    # Products: viewing only
    "products",

    # Purchases: viewing only
    "purchases",
    "view_purchase",

    # POS: daily sales operations
    "pos",
    "add_to_cart",
    "update_cart",
    "remove_from_cart",
    "clear_cart",
    "checkout",

    # Sales: viewing and order operations
    "sales",
    "sale_details",
    "mark_order_delivered",
    "cancel_sale",
    "create_refund",
    "complete_refund",

    # Inventory: viewing only
    "inventory"
}

@app.before_request
def check_user_access():

    # These routes do not require login
    if request.endpoint in ("login", "logout", "static"):
        return

    # Check whether a user is logged in
    if not session.get("user_id"):
        flash("Please log in to access BeanTrack.", "error")
        return redirect(url_for("login"))

    user_role = session.get("role")

    # Administrators have full access
    if user_role == "Administrator":
        return

    # Staff can only access approved endpoints
    if user_role == "Staff":

        if request.endpoint not in STAFF_ALLOWED_ENDPOINTS:
            flash("You do not have permission to access this feature.", "error")
            return redirect(url_for("dashboard"))

        # Staff can only view the Products page
        if request.endpoint == "products" and request.method not in ("GET", "HEAD"):
            flash("You do not have permission to modify products.", "error")
            return redirect(url_for("products"))

        return

    # Reject any unknown or invalid role
    session.clear()
    flash("Your account does not have a valid role. Please log in again.", "error")
    return redirect(url_for("login"))






@app.route("/")
@login_required
def dashboard():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # =====================================
            # 1. TOTAL ACTIVE INGREDIENTS
            # =====================================

            cursor.execute("""
                SELECT COUNT(*)
                FROM ingredients
                WHERE is_active = TRUE;
            """)

            total_ingredients = cursor.fetchone()[0]


            # =====================================
            # 2. TOTAL ACTIVE PRODUCTS
            # =====================================

            cursor.execute("""
                SELECT COUNT(*)
                FROM products
                WHERE is_active = TRUE;
            """)

            active_products = cursor.fetchone()[0]


            # =====================================
            # 3. TODAY'S COMPLETED ORDERS
            # =====================================

            cursor.execute("""
                SELECT COUNT(*)
                FROM orders
                WHERE order_date::date = CURRENT_DATE
                AND status = 'Completed';
            """)

            todays_orders = cursor.fetchone()[0]


            # =====================================
            # 4. TODAY'S REVENUE
            # =====================================

            cursor.execute("""
                SELECT COALESCE(SUM(o.total_amount), 0)
                FROM orders o
                WHERE o.order_date::date = CURRENT_DATE
                AND (
                    o.status = 'Completed'
                    OR (
                        o.status = 'Cancelled'
                        AND (
                            o.refund_decision = 'No Refund Required'
                            OR (
                                o.refund_decision = 'Refund Required'
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM refunds r
                                    WHERE r.order_id = o.order_id
                                    AND r.refund_status = 'Refunded'
                                )
                            )
                        )
                    )
                );
            """)

            todays_revenue = cursor.fetchone()[0]


            # =====================================
            # 5. SALES OVERVIEW - LAST 7 DAYS
            # =====================================

            cursor.execute("""
                SELECT
                    sales_days.sale_date::date,
                    COALESCE(SUM(o.total_amount), 0)
                FROM generate_series(
                    CURRENT_DATE - INTERVAL '6 days',
                    CURRENT_DATE,
                    INTERVAL '1 day'
                ) AS sales_days(sale_date)

                LEFT JOIN orders o
                    ON o.order_date::date = sales_days.sale_date::date
                    AND (
                        o.status = 'Completed'
                        OR (
                            o.status = 'Cancelled'
                            AND (
                                o.refund_decision = 'No Refund Required'
                                OR (
                                    o.refund_decision = 'Refund Required'
                                    AND NOT EXISTS (
                                        SELECT 1
                                        FROM refunds r
                                        WHERE r.order_id = o.order_id
                                        AND r.refund_status = 'Refunded'
                                    )
                                )
                            )
                        )
                    )

                GROUP BY sales_days.sale_date
                ORDER BY sales_days.sale_date;
            """)

            sales_rows = cursor.fetchall()

            sales_overview = [
                {
                    "date": row[0],
                    "revenue": float(row[1] or 0)
                }
                for row in sales_rows
            ]

            max_daily_revenue = max(
                (item["revenue"] for item in sales_overview),
                default=0
            )


            # =====================================
            # 6. INVENTORY OVERVIEW
            # =====================================

            cursor.execute("""
                SELECT
                    ingredient_name,
                    current_stock,
                    minimum_stock,
                    maximum_stock,
                    unit
                FROM ingredients
                WHERE is_active = TRUE
                ORDER BY
                    (current_stock < minimum_stock) DESC,
                    ingredient_name;
            """)

            inventory_rows = cursor.fetchall()

            inventory_items = []

            for row in inventory_rows:

                current_stock = float(row[1] or 0)
                minimum_stock = float(row[2] or 0)
                maximum_stock = float(row[3] or 0)

                stock_percentage = 0
                minimum_percentage = 0

                if maximum_stock > 0:

                    stock_percentage = min(
                        (current_stock / maximum_stock) * 100,
                        100
                    )

                    minimum_percentage = min(
                        (minimum_stock / maximum_stock) * 100,
                        100
                    )

                inventory_items.append({
                    "name": row[0],
                    "current_stock": current_stock,
                    "minimum_stock": minimum_stock,
                    "maximum_stock": maximum_stock,
                    "unit": row[4],
                    "stock_percentage": stock_percentage,
                    "minimum_percentage": minimum_percentage,
                    "is_low": current_stock < minimum_stock
                })


            # =====================================
            # 7. DASHBOARD PREDICTION HIGHLIGHTS
            # =====================================

            cursor.execute("""
                SELECT
                    p.product_id,
                    p.product_name,
                    p.selling_price,
                    EXTRACT(DOW FROM o.order_date)::INTEGER,
                    COALESCE(SUM(od.quantity), 0)

                FROM products p

                LEFT JOIN order_details od
                    ON p.product_id = od.product_id

                LEFT JOIN orders o
                    ON od.order_id = o.order_id
                    AND o.status = 'Completed'
                    AND o.order_date >= CURRENT_DATE - INTERVAL '28 days'
                    AND o.order_date < CURRENT_DATE

                WHERE p.is_active = TRUE

                GROUP BY
                    p.product_id,
                    p.product_name,
                    p.selling_price,
                    EXTRACT(DOW FROM o.order_date)

                ORDER BY p.product_name;
            """)

            prediction_rows = cursor.fetchall()

            dashboard_product_history = {}

            for row in prediction_rows:

                product_id = row[0]

                if product_id not in dashboard_product_history:

                    dashboard_product_history[product_id] = {
                        "price": Decimal(str(row[2])),
                        "weekday_sales": {}
                    }

                if row[3] is not None:

                    dashboard_product_history[product_id][
                        "weekday_sales"
                    ][row[3]] = Decimal(str(row[4]))


            dashboard_product_totals = {
                product_id: Decimal("0")
                for product_id in dashboard_product_history
            }

            dashboard_expected_revenue = Decimal("0")
            dashboard_expected_units = Decimal("0")

            for day_offset in range(1, 8):

                forecast_date = date.today() + timedelta(
                    days=day_offset
                )

                weekday = (forecast_date.weekday() + 1) % 7

                for product_id, product in (
                    dashboard_product_history.items()
                ):

                    historical_units = product[
                        "weekday_sales"
                    ].get(weekday, Decimal("0"))

                    expected_units = (
                        historical_units / Decimal("4")
                    )

                    dashboard_product_totals[product_id] += (
                        expected_units
                    )

                    dashboard_expected_units += expected_units

                    dashboard_expected_revenue += (
                        expected_units * product["price"]
                    )


            # =====================================
            # 8. PREDICTED INGREDIENT RESTOCKING
            # =====================================

            cursor.execute("""
                SELECT
                    i.ingredient_id,
                    i.current_stock,
                    i.minimum_stock,
                    i.maximum_stock,
                    active_recipes.product_id,
                    active_recipes.quantity_required

                FROM ingredients i

                LEFT JOIN (
                    SELECT
                        r.ingredient_id,
                        r.product_id,
                        r.quantity_required
                    FROM recipes r
                    INNER JOIN products p
                        ON r.product_id = p.product_id
                    WHERE p.is_active = TRUE
                ) AS active_recipes
                    ON i.ingredient_id = active_recipes.ingredient_id

                WHERE i.is_active = TRUE;
            """)

            dashboard_ingredient_rows = cursor.fetchall()

            dashboard_ingredients = {}

            for row in dashboard_ingredient_rows:

                ingredient_id = row[0]

                if ingredient_id not in dashboard_ingredients:

                    dashboard_ingredients[ingredient_id] = {
                        "stock": Decimal(str(row[1])),
                        "minimum": Decimal(str(row[2])),
                        "maximum": (
                            Decimal(str(row[3]))
                            if row[3] is not None
                            else None
                        ),
                        "expected_usage": Decimal("0")
                    }

                product_id = row[4]
                recipe_quantity = row[5]

                if (
                    product_id is not None
                    and recipe_quantity is not None
                ):

                    expected_product_units = (
                        dashboard_product_totals.get(
                            product_id,
                            Decimal("0")
                        )
                    )

                    dashboard_ingredients[
                        ingredient_id
                    ]["expected_usage"] += (
                        expected_product_units
                        * Decimal(str(recipe_quantity))
                    )


            dashboard_restock_count = 0

            for ingredient in dashboard_ingredients.values():

                required_stock = (
                    ingredient["minimum"]
                    + ingredient["expected_usage"]
                )

                suggested_order = max(
                    Decimal("0"),
                    required_stock - ingredient["stock"]
                )

                if ingredient["maximum"] is not None:

                    suggested_order = min(
                        suggested_order,
                        max(
                            Decimal("0"),
                            ingredient["maximum"]
                            - ingredient["stock"]
                        )
                    )

                if suggested_order > 0:
                    dashboard_restock_count += 1


            dashboard_expected_revenue = (
                dashboard_expected_revenue.quantize(
                    Decimal("0.01")
                )
            )

            dashboard_expected_units = (
                dashboard_expected_units.quantize(
                    Decimal("0.01")
                )
            )


            # =====================================
            # 9. BEST-SELLING PRODUCTS - LAST 30 DAYS
            # =====================================

            cursor.execute("""
                SELECT
                    p.product_id,
                    p.product_name,
                    COALESCE(SUM(od.quantity), 0) AS units_sold

                FROM products p

                INNER JOIN order_details od
                    ON p.product_id = od.product_id

                INNER JOIN orders o
                    ON od.order_id = o.order_id

                WHERE p.is_active = TRUE
                AND o.status = 'Completed'
                AND o.order_date >= CURRENT_DATE - INTERVAL '29 days'
                AND o.order_date < CURRENT_DATE + INTERVAL '1 day'

                GROUP BY
                    p.product_id,
                    p.product_name

                ORDER BY
                    units_sold DESC,
                    p.product_name

                LIMIT 5;
            """)

            best_selling_rows = cursor.fetchall()

            best_selling_products = [
                {
                    "name": row[1],
                    "units_sold": row[2]
                }
                for row in best_selling_rows
            ]


            # =====================================
            # 10. TRENDING PRODUCTS
            # COMPARE LATEST 7 DAYS WITH PREVIOUS 7 DAYS
            # =====================================

            cursor.execute("""
                SELECT
                    p.product_id,
                    p.product_name,

                    COALESCE(
                        SUM(od.quantity) FILTER (
                            WHERE o.order_date >=
                                CURRENT_DATE - INTERVAL '6 days'
                            AND o.order_date <
                                CURRENT_DATE + INTERVAL '1 day'
                        ),
                        0
                    ) AS current_units,

                    COALESCE(
                        SUM(od.quantity) FILTER (
                            WHERE o.order_date >=
                                CURRENT_DATE - INTERVAL '13 days'
                            AND o.order_date <
                                CURRENT_DATE - INTERVAL '6 days'
                        ),
                        0
                    ) AS previous_units

                FROM products p

                INNER JOIN order_details od
                    ON p.product_id = od.product_id

                INNER JOIN orders o
                    ON od.order_id = o.order_id

                WHERE p.is_active = TRUE
                AND o.status = 'Completed'
                AND o.order_date >= CURRENT_DATE - INTERVAL '13 days'
                AND o.order_date < CURRENT_DATE + INTERVAL '1 day'

                GROUP BY
                    p.product_id,
                    p.product_name

                HAVING
                    COALESCE(
                        SUM(od.quantity) FILTER (
                            WHERE o.order_date >=
                                CURRENT_DATE - INTERVAL '6 days'
                            AND o.order_date <
                                CURRENT_DATE + INTERVAL '1 day'
                        ),
                        0
                    )
                    >
                    COALESCE(
                        SUM(od.quantity) FILTER (
                            WHERE o.order_date >=
                                CURRENT_DATE - INTERVAL '13 days'
                            AND o.order_date <
                                CURRENT_DATE - INTERVAL '6 days'
                        ),
                        0
                    )

                ORDER BY
                    CASE
                        WHEN COALESCE(
                            SUM(od.quantity) FILTER (
                                WHERE o.order_date >=
                                    CURRENT_DATE - INTERVAL '13 days'
                                AND o.order_date <
                                    CURRENT_DATE - INTERVAL '6 days'
                            ),
                            0
                        ) = 0 THEN 1
                        ELSE 0
                    END DESC,

                    (
                        COALESCE(
                            SUM(od.quantity) FILTER (
                                WHERE o.order_date >=
                                    CURRENT_DATE - INTERVAL '6 days'
                                AND o.order_date <
                                    CURRENT_DATE + INTERVAL '1 day'
                            ),
                            0
                        )
                        -
                        COALESCE(
                            SUM(od.quantity) FILTER (
                                WHERE o.order_date >=
                                    CURRENT_DATE - INTERVAL '13 days'
                                AND o.order_date <
                                    CURRENT_DATE - INTERVAL '6 days'
                            ),
                            0
                        )
                    ) DESC,

                    p.product_name

                LIMIT 5;
            """)

            trending_rows = cursor.fetchall()

            trending_products = []

            for row in trending_rows:

                current_units = row[2]
                previous_units = row[3]

                if previous_units == 0:

                    growth_label = "New"
                    growth_percentage = None

                else:

                    growth_percentage = round(
                        (
                            (current_units - previous_units)
                            / previous_units
                        ) * 100,
                        1
                    )

                    growth_label = f"+{growth_percentage}%"

                trending_products.append({
                    "name": row[1],
                    "current_units": current_units,
                    "previous_units": previous_units,
                    "growth_label": growth_label,
                    "growth_percentage": growth_percentage
                })


        # =====================================
        # 11. LOAD DASHBOARD
        # =====================================

        return render_template(
            "dashboard.html",

            total_ingredients=total_ingredients,
            active_products=active_products,
            todays_orders=todays_orders,
            todays_revenue=todays_revenue,

            sales_overview=sales_overview,
            max_daily_revenue=max_daily_revenue,
            inventory_items=inventory_items,

            # Prediction highlights
            dashboard_expected_revenue=dashboard_expected_revenue,
            dashboard_expected_units=dashboard_expected_units,
            dashboard_restock_count=dashboard_restock_count,

            # Best-selling and trending products
            best_selling_products=best_selling_products,
            trending_products=trending_products
        )

    finally:
        connection.close()






@app.route("/ingredients", methods=["GET", "POST"])
@role_required("Administrator")
def ingredients():

    connection = get_db_connection()

    try:
        if request.method == "POST":

            ingredient_name = request.form.get("ingredient_name", "").strip()
            unit = request.form.get("unit", "").strip()
            minimum_stock = request.form.get("minimum_stock", "").strip()
            default_unit_cost = request.form.get("default_unit_cost", "").strip()
            maximum_stock = request.form.get("maximum_stock", "").strip()

            # Validate ingredient name
            if not ingredient_name:
                flash("Ingredient name is required.", "error")
                return redirect(url_for("ingredients"))

            # Validate unit
            if unit not in ["g", "ml", "pieces"]:
                flash("Please select a valid unit.", "error")
                return redirect(url_for("ingredients"))

            # Validate stock limits and cost
            try:
                minimum_stock = float(minimum_stock)
                default_unit_cost = float(default_unit_cost)
                maximum_stock = float(maximum_stock) if maximum_stock else None

                if minimum_stock < 0 or default_unit_cost < 0:
                    raise ValueError

                if maximum_stock is not None:
                    if maximum_stock < minimum_stock:
                        raise ValueError

            except ValueError:
                flash("Please enter valid stock and cost values.", "error")
                return redirect(url_for("ingredients"))

            try:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        INSERT INTO ingredients
                        (
                            ingredient_name,
                            unit,
                            current_stock,
                            minimum_stock,
                            maximum_stock,
                            default_unit_cost
                        )
                        VALUES (%s, %s, %s, %s, %s, %s);
                    """, (
                        ingredient_name,
                        unit,
                        0,
                        minimum_stock,
                        maximum_stock,
                        default_unit_cost
                    ))

                connection.commit()
                flash("Ingredient added successfully!", "success")

            except UniqueViolation:
                connection.rollback()
                flash(
                    "This ingredient already exists. Please edit its existing record.",
                    "error"
                )

            return redirect(url_for("ingredients", status="active"))

        # GET REQUEST
        search = request.args.get("search", "").strip()
        status = request.args.get("status", "active").strip().lower()

        if status not in ["active", "inactive"]:
            status = "active"

        is_active = status == "active"

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    ingredient_id,
                    ingredient_name,
                    unit,
                    current_stock,
                    minimum_stock,
                    maximum_stock,
                    default_unit_cost
                FROM ingredients
                WHERE is_active = %s
                AND ingredient_name ILIKE %s
                ORDER BY ingredient_name;
            """, (is_active, f"%{search}%"))

            ingredient_list = cursor.fetchall()

        return render_template(
            "ingredients.html",
            ingredients=ingredient_list,
            search=search,
            status=status
        )

    finally:
        connection.close()



@app.route("/ingredients/edit/<int:ingredient_id>", methods=["GET", "POST"])
@role_required("Administrator")
def edit_ingredient(ingredient_id):

    connection = get_db_connection()

    try:

        if request.method == "POST":

            ingredient_name = request.form.get("ingredient_name", "").strip()
            unit = request.form.get("unit", "").strip()
            minimum_stock = request.form.get("minimum_stock", "").strip()
            maximum_stock = request.form.get("maximum_stock", "").strip()
            default_unit_cost = request.form.get("default_unit_cost", "").strip()

            if not ingredient_name:
                flash("Ingredient name is required.", "error")
                return redirect(url_for(
                    "edit_ingredient",
                    ingredient_id=ingredient_id
                ))

            if unit not in ["g", "ml", "pieces"]:
                flash("Please select a valid unit.", "error")
                return redirect(url_for(
                    "edit_ingredient",
                    ingredient_id=ingredient_id
                ))

            try:
                minimum_stock = float(minimum_stock)
                default_unit_cost = float(default_unit_cost)
                maximum_stock = float(maximum_stock) if maximum_stock else None

                if minimum_stock < 0 or default_unit_cost < 0:
                    raise ValueError

                if maximum_stock is not None:
                    if maximum_stock < 0 or maximum_stock < minimum_stock:
                        raise ValueError

            except ValueError:
                flash("Please enter valid stock and cost values.", "error")
                return redirect(url_for(
                    "edit_ingredient",
                    ingredient_id=ingredient_id
                ))

            try:
                with connection.cursor() as cursor:

                    cursor.execute("""
                        SELECT current_stock, unit
                        FROM ingredients
                        WHERE ingredient_id = %s
                        AND is_active = TRUE;
                    """, (ingredient_id,))

                    existing = cursor.fetchone()

                    if existing is None:
                        flash("Ingredient not found.", "error")
                        return redirect(url_for("ingredients"))

                    old_unit = existing[1]

                    if unit != old_unit:

                        cursor.execute("""
                            SELECT
                                EXISTS (
                                    SELECT 1 FROM recipes
                                    WHERE ingredient_id = %s
                                )
                                OR
                                EXISTS (
                                    SELECT 1 FROM inventory_transactions
                                    WHERE ingredient_id = %s
                                );
                        """, (ingredient_id, ingredient_id))

                        unit_in_use = cursor.fetchone()[0]

                        if unit_in_use:
                            flash(
                                "Unit cannot be changed because this ingredient is already used in recipes or inventory transactions.",
                                "error"
                            )
                            return redirect(url_for(
                                "edit_ingredient",
                                ingredient_id=ingredient_id
                            ))

                    cursor.execute("""
                        UPDATE ingredients
                        SET ingredient_name = %s,
                            unit = %s,
                            minimum_stock = %s,
                            maximum_stock = %s,
                            default_unit_cost = %s
                        WHERE ingredient_id = %s
                        AND is_active = TRUE;
                    """, (
                        ingredient_name,
                        unit,
                        minimum_stock,
                        maximum_stock,
                        default_unit_cost,
                        ingredient_id
                    ))

                connection.commit()

                flash("Ingredient updated successfully!", "success")
                return redirect(url_for("ingredients"))

            except UniqueViolation:
                connection.rollback()
                flash("An ingredient with this name already exists.", "error")
                return redirect(url_for(
                    "edit_ingredient",
                    ingredient_id=ingredient_id
                ))

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    ingredient_id,
                    ingredient_name,
                    unit,
                    current_stock,
                    minimum_stock,
                    maximum_stock,
                    default_unit_cost
                FROM ingredients
                WHERE ingredient_id = %s
                AND is_active = TRUE;
            """, (ingredient_id,))

            ingredient = cursor.fetchone()

        if ingredient is None:
            flash("Ingredient not found.", "error")
            return redirect(url_for("ingredients"))

        return render_template(
            "edit_ingredient.html",
            ingredient=ingredient
        )

    finally:
        connection.close()




@app.route("/ingredients/deactivate/<int:ingredient_id>", methods=["POST"])
@role_required("Administrator")
def deactivate_ingredient(ingredient_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE ingredients
                SET is_active = FALSE
                WHERE ingredient_id = %s
                AND is_active = TRUE
                RETURNING ingredient_name;
            """, (ingredient_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Ingredient not found or already deactivated.", "error")
        else:
            connection.commit()
            flash(
                f"{result[0]} has been deactivated successfully.",
                "success"
            )

        return redirect(url_for("ingredients", status="active"))

    finally:
        connection.close()




@app.route("/ingredients/restore/<int:ingredient_id>", methods=["POST"])
@role_required("Administrator")
def restore_ingredient(ingredient_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE ingredients
                SET is_active = TRUE
                WHERE ingredient_id = %s
                AND is_active = FALSE
                RETURNING ingredient_name;
            """, (ingredient_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Ingredient not found or already active.", "error")
        else:
            connection.commit()
            flash(
                f"{result[0]} has been restored successfully.",
                "success"
            )

        return redirect(url_for("ingredients", status="inactive"))

    finally:
        connection.close()




@app.route("/products", methods=["GET", "POST"])
def products():

    # Only Administrators can add products
    if request.method == "POST" and session.get("role") != "Administrator":
        flash("You do not have permission to modify products.", "error")
        return redirect(url_for("products"))

    connection = get_db_connection()
    uploaded_filename = None

    try:

        if request.method == "POST":

            product_name = request.form.get("product_name", "").strip()
            description = request.form.get("description", "").strip()
            selling_price = request.form.get("selling_price", "").strip()
            image_file = request.files.get("product_image")

            if not product_name:
                flash("Product name is required.", "error")
                return redirect(url_for("products"))

            try:
                selling_price = float(selling_price)

                if selling_price < 0:
                    raise ValueError

            except ValueError:
                flash("Please enter a valid selling price.", "error")
                return redirect(url_for("products"))

            # Save optional product image
            try:
                uploaded_filename = save_product_image(image_file)

            except ValueError as error:
                flash(str(error), "error")
                return redirect(url_for("products"))

            try:
                with connection.cursor() as cursor:

                    cursor.execute("""
                        INSERT INTO products (
                            product_name,
                            description,
                            selling_price,
                            image_filename
                        )
                        VALUES (%s, %s, %s, %s);
                    """, (
                        product_name,
                        description or None,
                        selling_price,
                        uploaded_filename
                    ))

                connection.commit()

                flash("Product added successfully!", "success")
                return redirect(url_for("products"))

            except UniqueViolation:
                connection.rollback()

                if uploaded_filename:
                    delete_product_image(uploaded_filename)

                flash("A product with this name already exists.", "error")
                return redirect(url_for("products"))

            except Exception:
                connection.rollback()

                if uploaded_filename:
                    delete_product_image(uploaded_filename)

                raise

        search = request.args.get("search", "").strip()

        status = request.args.get("status", "active").strip().lower()

        if status not in ["active", "inactive"]:
            status = "active"

        is_active = status == "active"

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    product_id,
                    product_name,
                    description,
                    selling_price,
                    image_filename
                FROM products
                WHERE is_active = %s
                AND product_name ILIKE %s
                ORDER BY product_name;
            """, (is_active, f"%{search}%"))

            product_list = cursor.fetchall()

        return render_template(
            "products.html",
            products=product_list,
            search=search,
            status=status
        )

    finally:
        connection.close()


@app.route("/products/deactivate/<int:product_id>", methods=["POST"])
@role_required("Administrator")
def deactivate_product(product_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE products
                SET is_active = FALSE
                WHERE product_id = %s
                AND is_active = TRUE
                RETURNING product_name;
            """, (product_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Product not found or already deactivated.", "error")
        else:
            connection.commit()
            flash(
                f"{result[0]} has been deactivated successfully.",
                "success"
            )

        return redirect(url_for("products", status="active"))

    finally:
        connection.close()


@app.route("/products/restore/<int:product_id>", methods=["POST"])
@role_required("Administrator")
def restore_product(product_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE products
                SET is_active = TRUE
                WHERE product_id = %s
                AND is_active = FALSE
                RETURNING product_name;
            """, (product_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Product not found or already active.", "error")
        else:
            connection.commit()
            flash(
                f"{result[0]} has been restored successfully.",
                "success"
            )

        return redirect(url_for("products", status="inactive"))

    finally:
        connection.close()





@app.route("/products/edit/<int:product_id>", methods=["GET", "POST"])
@role_required("Administrator")
def edit_product(product_id):

    connection = get_db_connection()
    uploaded_filename = None

    try:

        if request.method == "POST":

            product_name = request.form.get("product_name", "").strip()
            description = request.form.get("description", "").strip()
            selling_price = request.form.get("selling_price", "").strip()
            image_file = request.files.get("product_image")

            if not product_name:
                flash("Product name is required.", "error")
                return redirect(url_for(
                    "edit_product",
                    product_id=product_id
                ))

            try:
                selling_price = float(selling_price)

                if selling_price < 0:
                    raise ValueError

            except ValueError:
                flash("Please enter a valid selling price.", "error")
                return redirect(url_for(
                    "edit_product",
                    product_id=product_id
                ))

            try:
                with connection.cursor() as cursor:

                    # Get the existing image
                    cursor.execute("""
                        SELECT image_filename
                        FROM products
                        WHERE product_id = %s
                        AND is_active = TRUE;
                    """, (product_id,))

                    existing_product = cursor.fetchone()

                if existing_product is None:
                    flash("Product not found.", "error")
                    return redirect(url_for("products"))

                old_filename = existing_product[0]

                # Save replacement image if one was uploaded
                try:
                    uploaded_filename = save_product_image(image_file)

                except ValueError as error:
                    flash(str(error), "error")
                    return redirect(url_for(
                        "edit_product",
                        product_id=product_id
                    ))

                with connection.cursor() as cursor:

                    cursor.execute("""
                        UPDATE products
                        SET product_name = %s,
                            description = %s,
                            selling_price = %s,
                            image_filename = COALESCE(
                                %s,
                                image_filename
                            )
                        WHERE product_id = %s
                        AND is_active = TRUE
                        RETURNING product_id;
                    """, (
                        product_name,
                        description or None,
                        selling_price,
                        uploaded_filename,
                        product_id
                    ))

                    updated_product = cursor.fetchone()

                if updated_product is None:
                    connection.rollback()

                    if uploaded_filename:
                        delete_product_image(uploaded_filename)

                    flash("Product not found.", "error")
                    return redirect(url_for("products"))

                connection.commit()

                # Delete old image only after successful update
                if uploaded_filename and old_filename:
                    delete_product_image(old_filename)

                flash("Product updated successfully!", "success")
                return redirect(url_for("products"))

            except UniqueViolation:
                connection.rollback()

                if uploaded_filename:
                    delete_product_image(uploaded_filename)

                flash("A product with this name already exists.", "error")
                return redirect(url_for(
                    "edit_product",
                    product_id=product_id
                ))

            except Exception:
                connection.rollback()

                if uploaded_filename:
                    delete_product_image(uploaded_filename)

                raise

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    product_id,
                    product_name,
                    description,
                    selling_price,
                    image_filename
                FROM products
                WHERE product_id = %s
                AND is_active = TRUE;
            """, (product_id,))

            product = cursor.fetchone()

        if product is None:
            flash("Product not found.", "error")
            return redirect(url_for("products"))

        return render_template(
            "edit_product.html",
            product=product
        )

    finally:
        connection.close()




@app.route("/recipes", methods=["GET", "POST"])
@role_required("Administrator")
def recipes():

    connection = get_db_connection()

    try:
        if request.method == "POST":

            product_id = request.form.get("product_id", "").strip()
            ingredient_id = request.form.get("ingredient_id", "").strip()
            quantity_required = request.form.get("quantity_required", "").strip()

            try:
                product_id = int(product_id)
                ingredient_id = int(ingredient_id)
                quantity_required = Decimal(quantity_required)

                if product_id <= 0 or ingredient_id <= 0:
                    raise ValueError

                if not quantity_required.is_finite() or quantity_required <= 0:
                    raise ValueError

            except (ValueError, InvalidOperation):
                flash("Please enter valid recipe details.", "error")
                return redirect(url_for("recipes"))

            try:
                with connection.cursor() as cursor:

                    # Verify active product and ingredient
                    cursor.execute("""
                        SELECT
                            EXISTS (
                                SELECT 1 FROM products
                                WHERE product_id = %s
                                AND is_active = TRUE
                            ),
                            EXISTS (
                                SELECT 1 FROM ingredients
                                WHERE ingredient_id = %s
                                AND is_active = TRUE
                            );
                    """, (product_id, ingredient_id))

                    product_exists, ingredient_exists = cursor.fetchone()

                    if not product_exists or not ingredient_exists:
                        flash(
                            "Please select an active product and ingredient.",
                            "error"
                        )
                        return redirect(url_for("recipes"))

                    # Add ingredient to product recipe
                    cursor.execute("""
                        INSERT INTO recipes
                        (product_id, ingredient_id, quantity_required)
                        VALUES (%s, %s, %s);
                    """, (product_id, ingredient_id, quantity_required))

                connection.commit()
                flash("Recipe ingredient added successfully!", "success")

            except UniqueViolation:
                connection.rollback()
                flash(
                    "This ingredient is already added to this product's recipe.",
                    "error"
                )

            return redirect(url_for("recipes"))

        with connection.cursor() as cursor:

            # Get active products
            cursor.execute("""
                SELECT product_id, product_name, description, selling_price
                FROM products
                WHERE is_active = TRUE
                ORDER BY product_name;
            """)

            product_list = cursor.fetchall()


            cursor.execute("""
                SELECT ingredient_id, ingredient_name, unit
                FROM ingredients
                WHERE is_active = TRUE
                ORDER BY ingredient_name;
            """)

            ingredient_list = cursor.fetchall()

            # Get recipe ingredients
            cursor.execute("""
                SELECT
                    r.recipe_id,
                    r.product_id,
                    i.ingredient_id,
                    i.ingredient_name,
                    r.quantity_required,
                    i.unit
                FROM recipes r
                JOIN ingredients i
                    ON r.ingredient_id = i.ingredient_id
                JOIN products p
                    ON r.product_id = p.product_id
                WHERE p.is_active = TRUE
                ORDER BY p.product_name, i.ingredient_name;
            """)

            recipe_rows = cursor.fetchall()

        # Group ingredients by product
        recipe_map = {}

        for row in recipe_rows:

            product_id = row[1]

            if product_id not in recipe_map:
                recipe_map[product_id] = []

            recipe_map[product_id].append({
                "recipe_id": row[0],
                "ingredient_id": row[2],
                "ingredient_name": row[3],
                "quantity": row[4],
                "unit": row[5]
            })

        # Prepare product cards
        product_cards = []

        for product in product_list:

            product_id = product[0]

            ingredients_for_product = recipe_map.get(product_id, [])

            product_cards.append({
                "product_id": product_id,
                "product_name": product[1],
                "description": product[2],
                "selling_price": product[3],
                "ingredients": ingredients_for_product,
                "ingredient_count": len(ingredients_for_product),
                "is_configured": len(ingredients_for_product) > 0
            })

        return render_template(
    "recipes.html",
    products=product_list,
    ingredients=ingredient_list,
    product_cards=product_cards
)

    finally:
        connection.close()


@app.route("/recipes/edit/<int:recipe_id>", methods=["POST"])
@role_required("Administrator")
def edit_recipe(recipe_id):

    quantity_required = request.form.get(
        "quantity_required", ""
    ).strip()

    try:
        quantity_required = Decimal(quantity_required)

        if not quantity_required.is_finite() or quantity_required <= 0:
            raise ValueError

    except (ValueError, InvalidOperation):
        flash("Please enter a valid positive quantity.", "error")
        return redirect(url_for("recipes"))

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                UPDATE recipes r
                SET quantity_required = %s
                FROM products p, ingredients i
                WHERE r.recipe_id = %s
                AND r.product_id = p.product_id
                AND r.ingredient_id = i.ingredient_id
                AND p.is_active = TRUE
                AND i.is_active = TRUE
                RETURNING r.recipe_id;
            """, (quantity_required, recipe_id))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Recipe ingredient not found or inactive.", "error")
        else:
            connection.commit()
            flash("Recipe quantity updated successfully!", "success")

    finally:
        connection.close()

    return redirect(url_for("recipes"))


@app.route("/recipes/delete/<int:recipe_id>", methods=["POST"])
@role_required("Administrator")
def delete_recipe(recipe_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                DELETE FROM recipes r
                USING products p, ingredients i
                WHERE r.recipe_id = %s
                AND r.product_id = p.product_id
                AND r.ingredient_id = i.ingredient_id
                AND p.is_active = TRUE
                AND i.is_active = TRUE
                RETURNING r.recipe_id;
            """, (recipe_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Recipe ingredient not found or inactive.", "error")
        else:
            connection.commit()
            flash("Recipe ingredient removed successfully!", "success")

    finally:
        connection.close()

    return redirect(url_for("recipes"))




@app.route("/suppliers", methods=["GET", "POST"])
@role_required("Administrator")
def suppliers():

    connection = get_db_connection()

    try:
        if request.method == "POST":

            supplier_name = request.form.get("supplier_name", "").strip()
            contact_person = request.form.get("contact_person", "").strip()
            phone = request.form.get("phone", "").strip()
            email = request.form.get("email", "").strip()
            address = request.form.get("address", "").strip()

            if not supplier_name:
                flash("Supplier name is required.", "error")
                return redirect(url_for("suppliers"))

            try:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        INSERT INTO suppliers
                        (supplier_name, contact_person, phone, email, address)
                        VALUES (%s, %s, %s, %s, %s);
                    """, (
                        supplier_name,
                        contact_person or None,
                        phone or None,
                        email or None,
                        address or None
                    ))

                connection.commit()
                flash("Supplier added successfully!", "success")

            except UniqueViolation:
                connection.rollback()
                flash("This supplier already exists.", "error")

            return redirect(url_for("suppliers"))

        search = request.args.get("search", "").strip()
        status = request.args.get("status", "active")

        search_pattern = f"%{search}%"

        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    supplier_id,
                    supplier_name,
                    contact_person,
                    phone,
                    email,
                    address,
                    is_active

                FROM suppliers

                WHERE
                    (
                        (%s = 'active' AND is_active = TRUE)
                        OR
                        (%s = 'inactive' AND is_active = FALSE)
                        OR
                        (%s = 'all')
                    )

                AND (
                    supplier_name ILIKE %s
                    OR COALESCE(contact_person, '') ILIKE %s
                    OR COALESCE(phone, '') ILIKE %s
                    OR COALESCE(email, '') ILIKE %s
                )

                ORDER BY supplier_name;
            """, (
                status,
                status,
                status,
                search_pattern,
                search_pattern,
                search_pattern,
                search_pattern
            ))

            supplier_list = cursor.fetchall()

        return render_template(
            "suppliers.html",
            suppliers=supplier_list,
            search=search,
            status=status
        )

    finally:
        connection.close()



@app.route("/suppliers/edit/<int:supplier_id>", methods=["GET", "POST"])
@role_required("Administrator")
def edit_supplier(supplier_id):

    connection = get_db_connection()

    try:
        if request.method == "POST":

            supplier_name = request.form.get("supplier_name", "").strip()
            contact_person = request.form.get("contact_person", "").strip()
            phone = request.form.get("phone", "").strip()
            email = request.form.get("email", "").strip()
            address = request.form.get("address", "").strip()

            if not supplier_name:
                flash("Supplier name is required.", "error")
                return redirect(url_for("edit_supplier", supplier_id=supplier_id))

            try:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        UPDATE suppliers
                        SET supplier_name = %s,
                            contact_person = %s,
                            phone = %s,
                            email = %s,
                            address = %s
                        WHERE supplier_id = %s
                        AND is_active = TRUE
                        RETURNING supplier_id;
                    """, (
                        supplier_name,
                        contact_person or None,
                        phone or None,
                        email or None,
                        address or None,
                        supplier_id
                    ))

                    result = cursor.fetchone()

                if result is None:
                    connection.rollback()
                    flash("Active supplier not found.", "error")
                    return redirect(url_for("suppliers"))

                connection.commit()
                flash("Supplier updated successfully!", "success")

            except UniqueViolation:
                connection.rollback()
                flash("A supplier with this name already exists.", "error")
                return redirect(url_for("edit_supplier", supplier_id=supplier_id))

            return redirect(url_for("suppliers"))

        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT
                    supplier_id,
                    supplier_name,
                    contact_person,
                    phone,
                    email,
                    address
                FROM suppliers
                WHERE supplier_id = %s
                AND is_active = TRUE;
            """, (supplier_id,))

            supplier = cursor.fetchone()

        if supplier is None:
            flash("Active supplier not found.", "error")
            return redirect(url_for("suppliers"))

        return render_template("edit_supplier.html", supplier=supplier)

    finally:
        connection.close()



@app.route("/suppliers/deactivate/<int:supplier_id>", methods=["POST"])
@role_required("Administrator")
def deactivate_supplier(supplier_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE suppliers
                SET is_active = FALSE
                WHERE supplier_id = %s
                AND is_active = TRUE
                RETURNING supplier_id;
            """, (supplier_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Active supplier not found.", "error")
        else:
            connection.commit()
            flash("Supplier deactivated successfully!", "success")

    finally:
        connection.close()

    return redirect(url_for("suppliers"))


@app.route("/suppliers/restore/<int:supplier_id>", methods=["POST"])
@role_required("Administrator")
def restore_supplier(supplier_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                UPDATE suppliers
                SET is_active = TRUE
                WHERE supplier_id = %s
                AND is_active = FALSE
                RETURNING supplier_id;
            """, (supplier_id,))

            result = cursor.fetchone()

        if result is None:
            connection.rollback()
            flash("Inactive supplier not found.", "error")
        else:
            connection.commit()
            flash("Supplier restored successfully!", "success")

    finally:
        connection.close()

    return redirect(url_for("suppliers", status="inactive"))



@app.route("/purchases")
def purchases():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    p.purchase_id,
                    s.supplier_name,
                    p.invoice_number,
                    p.purchase_date,
                    p.total_amount,
                    p.status
                FROM purchases p
                JOIN suppliers s
                    ON p.supplier_id = s.supplier_id
                ORDER BY p.purchase_id DESC;
            """)

            purchase_list = cursor.fetchall()

        return render_template(
            "purchases.html",
            purchases=purchase_list
        )

    finally:
        connection.close()


@app.route("/purchases/add", methods=["GET", "POST"])
def add_purchase():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            if request.method == "POST":

                supplier_id = request.form.get("supplier_id", "").strip()
                invoice_number = request.form.get("invoice_number", "").strip()
                purchase_date = request.form.get("purchase_date", "").strip()
                notes = request.form.get("notes", "").strip()

                if not supplier_id or not purchase_date:
                    flash("Please select a supplier and purchase date.", "error")
                    return redirect(url_for("add_purchase"))

                try:
                    supplier_id = int(supplier_id)

                    if supplier_id <= 0:
                        raise ValueError

                    cursor.execute("""
                        SELECT supplier_id
                        FROM suppliers
                        WHERE supplier_id = %s
                          AND is_active = TRUE;
                    """, (supplier_id,))

                    if not cursor.fetchone():
                        flash("Please select a valid active supplier.", "error")
                        return redirect(url_for("add_purchase"))

                    cursor.execute("""
                        INSERT INTO purchases (
                            supplier_id,
                            invoice_number,
                            purchase_date,
                            notes,
                            status,
                            total_amount
                        )
                        VALUES (%s, %s, %s, %s, 'Draft', 0)
                        RETURNING purchase_id;
                    """, (
                        supplier_id,
                        invoice_number or None,
                        purchase_date,
                        notes or None
                    ))

                    purchase_id = cursor.fetchone()[0]

                    connection.commit()

                    flash("Purchase draft created successfully.", "success")

                    return redirect(
                        url_for("view_purchase", purchase_id=purchase_id)
                    )

                except ValueError:
                    connection.rollback()
                    flash("Invalid supplier selection.", "error")

                except UniqueViolation:
                    connection.rollback()
                    flash("This invoice number already exists.", "error")

            cursor.execute("""
                SELECT supplier_id, supplier_name
                FROM suppliers
                WHERE is_active = TRUE
                ORDER BY supplier_name;
            """)

            supplier_list = cursor.fetchall()

        return render_template(
            "add_purchase.html",
            suppliers=supplier_list
        )

    finally:
        connection.close()


@app.route("/purchases/<int:purchase_id>")
def view_purchase(purchase_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    p.purchase_id,
                    s.supplier_name,
                    p.invoice_number,
                    p.purchase_date,
                    p.status,
                    p.total_amount
                FROM purchases p
                JOIN suppliers s
                    ON p.supplier_id = s.supplier_id
                WHERE p.purchase_id = %s;
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if not purchase:
                flash("Purchase not found.", "error")
                return redirect(url_for("purchases"))

            cursor.execute("""
                SELECT
                    pd.purchase_detail_id,
                    i.ingredient_name,
                    pd.quantity,
                    i.unit,
                    pd.unit_cost,
                    pd.line_total,
                    pd.batch_number,
                    pd.expiry_date
                FROM purchase_details pd
                JOIN ingredients i
                    ON pd.ingredient_id = i.ingredient_id
                WHERE pd.purchase_id = %s
                ORDER BY pd.purchase_detail_id;
            """, (purchase_id,))

            detail_list = cursor.fetchall()

            cursor.execute("""
                SELECT
                    ingredient_id,
                    ingredient_name,
                    unit
                FROM ingredients
                WHERE is_active = TRUE
                ORDER BY ingredient_name;
            """)

            ingredient_list = cursor.fetchall()

        return render_template(
            "purchase_details.html",
            purchase=purchase,
            details=detail_list,
            ingredients=ingredient_list
        )

    finally:
        connection.close()


@app.route("/purchases/<int:purchase_id>/add-detail", methods=["POST"])
def add_purchase_detail(purchase_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Lock the purchase before modifying its details.
            cursor.execute("""
                SELECT status
                FROM purchases
                WHERE purchase_id = %s
                FOR UPDATE;
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if not purchase:
                flash("Purchase not found.", "error")
                return redirect(url_for("purchases"))

            if purchase[0] != "Draft":
                flash("Only draft purchases can be modified.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            ingredient_id = request.form.get("ingredient_id", "").strip()
            quantity = request.form.get("quantity", "").strip()
            unit_cost = request.form.get("unit_cost", "").strip()
            batch_number = request.form.get("batch_number", "").strip()
            expiry_date = request.form.get("expiry_date", "").strip()

            # Validate submitted values.
            try:
                ingredient_id = int(ingredient_id)
                quantity = Decimal(quantity)
                unit_cost = Decimal(unit_cost)

                if ingredient_id <= 0:
                    raise ValueError

                if not quantity.is_finite() or not unit_cost.is_finite():
                    raise ValueError

                if quantity <= 0 or unit_cost < 0:
                    raise ValueError

            except (ValueError, InvalidOperation):
                flash(
                    "Please enter valid ingredient, quantity and unit cost.",
                    "error"
                )
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Verify that the ingredient is active.
            cursor.execute("""
                SELECT ingredient_id
                FROM ingredients
                WHERE ingredient_id = %s
                  AND is_active = TRUE;
            """, (ingredient_id,))

            if not cursor.fetchone():
                flash("Please select a valid active ingredient.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Prevent duplicate ingredient entries.
            cursor.execute("""
                SELECT purchase_detail_id
                FROM purchase_details
                WHERE purchase_id = %s
                  AND ingredient_id = %s;
            """, (purchase_id, ingredient_id))

            if cursor.fetchone():
                flash(
                    "This ingredient is already included in this purchase.",
                    "error"
                )
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            line_total = quantity * unit_cost

            cursor.execute("""
                INSERT INTO purchase_details (
                    purchase_id,
                    ingredient_id,
                    quantity,
                    unit_cost,
                    line_total,
                    batch_number,
                    expiry_date
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s);
            """, (
                purchase_id,
                ingredient_id,
                quantity,
                unit_cost,
                line_total,
                batch_number or None,
                expiry_date or None
            ))

            # Recalculate purchase total.
            cursor.execute("""
                UPDATE purchases
                SET total_amount = (
                    SELECT COALESCE(SUM(line_total), 0)
                    FROM purchase_details
                    WHERE purchase_id = %s
                )
                WHERE purchase_id = %s
                  AND status = 'Draft';
            """, (purchase_id, purchase_id))

            connection.commit()

            flash("Ingredient added to purchase successfully.", "success")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    return redirect(url_for("view_purchase", purchase_id=purchase_id))


@app.route(
    "/purchases/<int:purchase_id>/delete-detail/<int:detail_id>",
    methods=["POST"]
)
def delete_purchase_detail(purchase_id, detail_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Lock the purchase before deleting a detail.
            cursor.execute("""
                SELECT status
                FROM purchases
                WHERE purchase_id = %s
                FOR UPDATE;
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if not purchase:
                flash("Purchase not found.", "error")
                return redirect(url_for("purchases"))

            if purchase[0] != "Draft":
                flash("Only draft purchases can be modified.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            cursor.execute("""
                DELETE FROM purchase_details
                WHERE purchase_detail_id = %s
                  AND purchase_id = %s;
            """, (detail_id, purchase_id))

            if cursor.rowcount == 0:
                flash("Purchase ingredient not found.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            cursor.execute("""
                UPDATE purchases
                SET total_amount = (
                    SELECT COALESCE(SUM(line_total), 0)
                    FROM purchase_details
                    WHERE purchase_id = %s
                )
                WHERE purchase_id = %s;
            """, (purchase_id, purchase_id))

            connection.commit()

            flash("Purchase ingredient removed successfully.", "success")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    return redirect(url_for("view_purchase", purchase_id=purchase_id))


@app.route(
    "/purchases/<int:purchase_id>/edit-detail/<int:detail_id>",
    methods=["POST"]
)
def edit_purchase_detail(purchase_id, detail_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Lock the purchase before editing.
            cursor.execute("""
                SELECT status
                FROM purchases
                WHERE purchase_id = %s
                FOR UPDATE;
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if not purchase:
                flash("Purchase not found.", "error")
                return redirect(url_for("purchases"))

            if purchase[0] != "Draft":
                flash("Only draft purchases can be edited.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Get updated values.
            quantity = request.form.get("quantity", "").strip()
            unit_cost = request.form.get("unit_cost", "").strip()

            # Validate values.
            try:
                quantity = Decimal(quantity)
                unit_cost = Decimal(unit_cost)

                if not quantity.is_finite() or not unit_cost.is_finite():
                    raise ValueError

                if quantity <= 0 or unit_cost < 0:
                    raise ValueError

            except (ValueError, InvalidOperation):
                flash(
                    "Please enter a valid quantity and unit cost.",
                    "error"
                )
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Calculate the updated line total.
            line_total = quantity * unit_cost

            # Update only the selected purchase ingredient.
            cursor.execute("""
                UPDATE purchase_details
                SET quantity = %s,
                    unit_cost = %s,
                    line_total = %s
                WHERE purchase_detail_id = %s
                  AND purchase_id = %s
                RETURNING purchase_detail_id;
            """, (
                quantity,
                unit_cost,
                line_total,
                detail_id,
                purchase_id
            ))

            if not cursor.fetchone():
                flash("Purchase ingredient not found.", "error")
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Recalculate the complete purchase total.
            cursor.execute("""
                UPDATE purchases
                SET total_amount = (
                    SELECT COALESCE(SUM(line_total), 0)
                    FROM purchase_details
                    WHERE purchase_id = %s
                )
                WHERE purchase_id = %s
                  AND status = 'Draft';
            """, (purchase_id, purchase_id))

            connection.commit()

            flash(
                "Purchase ingredient updated successfully.",
                "success"
            )

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    return redirect(
        url_for("view_purchase", purchase_id=purchase_id)
    )



@app.route("/purchases/<int:purchase_id>/receive", methods=["POST"])
def receive_purchase(purchase_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Lock the purchase to prevent simultaneous modifications
            # and duplicate confirmation.
            cursor.execute("""
                SELECT status
                FROM purchases
                WHERE purchase_id = %s
                FOR UPDATE;
            """, (purchase_id,))

            purchase = cursor.fetchone()

            if not purchase:
                flash("Purchase not found.", "error")
                return redirect(url_for("purchases"))

            if purchase[0] != "Draft":
                flash(
                    "This purchase has already been processed.",
                    "error"
                )
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Aggregate quantities by ingredient before updating stock.
            # This also handles duplicate detail rows safely.
            cursor.execute("""
                WITH item_totals AS (
                    SELECT
                        ingredient_id,
                        SUM(quantity) AS quantity
                    FROM purchase_details
                    WHERE purchase_id = %s
                    GROUP BY ingredient_id
                )
                SELECT
                    i.ingredient_id,
                    i.ingredient_name,
                    t.quantity,
                    i.current_stock
                FROM item_totals t
                JOIN ingredients i
                    ON t.ingredient_id = i.ingredient_id
                ORDER BY i.ingredient_id
                FOR UPDATE OF i;
            """, (purchase_id,))

            purchase_items = cursor.fetchall()

            if not purchase_items:
                flash(
                    "Cannot confirm an empty purchase.",
                    "error"
                )
                return redirect(
                    url_for("view_purchase", purchase_id=purchase_id)
                )

            # Update stock and record inventory transactions.
            for item in purchase_items:

                ingredient_id = item[0]
                quantity = item[2]
                stock_before = item[3]

                stock_after = stock_before + quantity

                cursor.execute("""
                    UPDATE ingredients
                    SET current_stock = %s
                    WHERE ingredient_id = %s;
                """, (stock_after, ingredient_id))

                cursor.execute("""
                    INSERT INTO inventory_transactions (
                        ingredient_id,
                        transaction_type,
                        quantity_change,
                        stock_before,
                        stock_after,
                        reference_id,
                        reason
                    )
                    VALUES (%s, 'Purchase', %s, %s, %s, %s, %s);
                """, (
                    ingredient_id,
                    quantity,
                    stock_before,
                    stock_after,
                    purchase_id,
                    f"Purchase #{purchase_id} received"
                ))

            # Change the purchase status only after stock updates.
            cursor.execute("""
                UPDATE purchases
                SET status = 'Received'
                WHERE purchase_id = %s
                  AND status = 'Draft';
            """, (purchase_id,))

            if cursor.rowcount != 1:
                raise RuntimeError("Purchase status could not be updated.")

            connection.commit()

            flash(
                "Purchase confirmed successfully. Ingredient stock has been updated.",
                "success"
            )

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    return redirect(url_for("view_purchase", purchase_id=purchase_id))




@app.route("/pos")
def pos():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    p.product_id,
                    p.product_name,
                    p.selling_price,
                    COUNT(r.recipe_id) AS recipe_ingredient_count,
                    CASE
                        WHEN COUNT(r.recipe_id) = 0 THEN FALSE
                        WHEN BOOL_AND(
                            i.is_active
                            AND i.current_stock >= r.quantity_required
                        ) THEN TRUE
                        ELSE FALSE
                    END AS is_available
                FROM products p
                LEFT JOIN recipes r
                    ON p.product_id = r.product_id
                LEFT JOIN ingredients i
                    ON r.ingredient_id = i.ingredient_id
                WHERE p.is_active = TRUE
                GROUP BY
                    p.product_id,
                    p.product_name,
                    p.selling_price
                ORDER BY p.product_name;
            """)

            products = cursor.fetchall()

        # Prepare cart using current database product information
        cart = session.get("pos_cart", {})
        cart_items = []
        cart_total = Decimal("0.00")

        for product in products:

            product_id = product[0]
            product_key = str(product_id)
            quantity = cart.get(product_key, 0)

            if quantity > 0:

                unit_price = product[2]
                line_total = unit_price * quantity

                cart_items.append((
                    product_id,
                    product[1],
                    unit_price,
                    quantity,
                    line_total
                ))

                cart_total += line_total

        return render_template(
            "pos.html",
            products=products,
            cart_items=cart_items,
            cart_total=cart_total
        )

    finally:
        connection.close()


@app.route("/pos/add", methods=["POST"])
def add_to_cart():

    product_id = request.form.get("product_id", type=int)
    quantity = request.form.get("quantity", type=int)

    if not product_id or not quantity or quantity < 1:
        flash("Please select a valid product and quantity.", "error")
        return redirect(url_for("pos"))

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT p.product_id
                FROM products p
                WHERE p.product_id = %s
                  AND p.is_active = TRUE
                  AND EXISTS (
                      SELECT 1
                      FROM recipes r
                      WHERE r.product_id = p.product_id
                  );
            """, (product_id,))

            product = cursor.fetchone()

        if not product:
            flash("This product is unavailable or has no recipe.", "error")
            return redirect(url_for("pos"))

        cart = session.get("pos_cart", {})

        product_key = str(product_id)
        cart[product_key] = cart.get(product_key, 0) + quantity

        session["pos_cart"] = cart

        flash("Product added to cart.", "success")

        return redirect(url_for("pos"))

    finally:
        connection.close()


@app.route("/pos/update", methods=["POST"])
def update_cart():

    product_id = request.form.get("product_id", type=int)
    quantity = request.form.get("quantity", type=int)

    cart = session.get("pos_cart", {})
    product_key = str(product_id) if product_id else None

    if not product_key or product_key not in cart:
        flash("Product was not found in your cart.", "error")

    elif quantity is None or quantity < 1:
        flash("Quantity must be at least 1.", "error")

    else:
        cart[product_key] = quantity
        session["pos_cart"] = cart
        flash("Cart quantity updated.", "success")

    return redirect(url_for("pos"))


@app.route("/pos/remove", methods=["POST"])
def remove_from_cart():

    product_id = request.form.get("product_id", type=int)

    cart = session.get("pos_cart", {})

    if product_id:
        cart.pop(str(product_id), None)

    session["pos_cart"] = cart

    flash("Product removed from cart.", "success")

    return redirect(url_for("pos"))


@app.route("/pos/clear", methods=["POST"])
def clear_cart():

    session.pop("pos_cart", None)

    flash("Cart cleared.", "success")

    return redirect(url_for("pos"))


@app.route("/checkout", methods=["POST"])
def checkout():

    cart = session.get("pos_cart", {})

    payment_method = request.form.get("payment_method")

    # Validate payment method
    if payment_method not in ("Cash", "Card", "Other"):
        flash("Please select a valid payment method.", "error")
        return redirect(url_for("pos"))

    # Validate cart
    if not isinstance(cart, dict) or not cart:
        flash("Your cart is empty.", "error")
        return redirect(url_for("pos"))

    validated_cart = {}

    try:
        for product_key, quantity in cart.items():

            product_id = int(product_key)
            quantity = int(quantity)

            if product_id <= 0 or quantity <= 0:
                raise ValueError

            validated_cart[product_id] = quantity

    except (ValueError, TypeError):
        flash("Your cart contains invalid product information.", "error")
        return redirect(url_for("pos"))

    connection = get_db_connection()

    try:

        with connection.cursor() as cursor:

            product_ids = list(validated_cart.keys())

            # 1. Retrieve active products and current prices
            cursor.execute("""
                SELECT
                    product_id,
                    product_name,
                    selling_price
                FROM products
                WHERE product_id = ANY(%s)
                  AND is_active = TRUE
                ORDER BY product_id;
            """, (product_ids,))

            product_rows = cursor.fetchall()

            products = {
                row[0]: {
                    "name": row[1],
                    "price": row[2]
                }
                for row in product_rows
            }

            if len(products) != len(validated_cart):
                raise ValueError(
                    "One or more products are no longer available."
                )

            # 2. Retrieve recipes for all cart products
            cursor.execute("""
                SELECT
                    r.product_id,
                    r.ingredient_id,
                    r.quantity_required
                FROM recipes r
                WHERE r.product_id = ANY(%s)
                ORDER BY r.ingredient_id, r.product_id;
            """, (product_ids,))

            recipe_rows = cursor.fetchall()

            recipes_by_product = {}
            required_stock = {}

            for row in recipe_rows:

                product_id = row[0]
                ingredient_id = row[1]
                quantity_required = row[2]

                recipes_by_product.setdefault(
                    product_id, []
                ).append((ingredient_id, quantity_required))

                total_required = (
                    quantity_required * validated_cart[product_id]
                )

                required_stock[ingredient_id] = (
                    required_stock.get(ingredient_id, Decimal("0"))
                    + total_required
                )

            # Every product must have a recipe
            for product_id in product_ids:

                if not recipes_by_product.get(product_id):
                    raise ValueError(
                        f"{products[product_id]['name']} has no recipe."
                    )

            # 3. Lock ingredient rows in a consistent order
            ingredient_ids = sorted(required_stock.keys())

            cursor.execute("""
                SELECT
                    ingredient_id,
                    current_stock,
                    is_active,
                    default_unit_cost
                FROM ingredients
                WHERE ingredient_id = ANY(%s)
                ORDER BY ingredient_id
                FOR UPDATE;
            """, (ingredient_ids,))

            ingredient_rows = cursor.fetchall()

            ingredients = {
                row[0]: {
                    "stock": row[1],
                    "active": row[2],
                    "cost": row[3]
                }
                for row in ingredient_rows
            }

            if len(ingredients) != len(ingredient_ids):
                raise ValueError(
                    "One or more recipe ingredients no longer exist."
                )

            # 4. Validate ingredient availability
            for ingredient_id, quantity_needed in required_stock.items():

                ingredient = ingredients[ingredient_id]

                if not ingredient["active"]:
                    raise ValueError(
                        f"Ingredient ID {ingredient_id} is inactive."
                    )

                if ingredient["stock"] < quantity_needed:
                    raise ValueError(
                        f"Insufficient stock for ingredient ID "
                        f"{ingredient_id}. Required: {quantity_needed}, "
                        f"Available: {ingredient['stock']}."
                    )

            # 5. Calculate order total using current prices
            order_total = Decimal("0.00")

            for product_id, quantity in validated_cart.items():

                unit_price = products[product_id]["price"]

                order_total += unit_price * quantity

            # 6. Create order
            cursor.execute("""
                INSERT INTO orders (
                    total_amount,
                    payment_method,
                    status
                )
                VALUES (%s, %s, 'Completed')
                RETURNING order_id;
            """, (order_total, payment_method))

            order_id = cursor.fetchone()[0]

            # 7. Create order details and ingredient usage records
            for product_id, quantity in validated_cart.items():

                unit_price = products[product_id]["price"]

                line_total = unit_price * quantity

                cursor.execute("""
                    INSERT INTO order_details (
                        order_id,
                        product_id,
                        quantity,
                        unit_price,
                        line_total
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING order_detail_id;
                """, (
                    order_id,
                    product_id,
                    quantity,
                    unit_price,
                    line_total
                ))

                order_detail_id = cursor.fetchone()[0]

                for ingredient_id, recipe_quantity in (
                    recipes_by_product[product_id]
                ):

                    quantity_used = recipe_quantity * quantity

                    unit_cost = ingredients[ingredient_id]["cost"]

                    total_cost = quantity_used * unit_cost

                    cursor.execute("""
                        INSERT INTO order_ingredient_usage (
                            order_detail_id,
                            ingredient_id,
                            quantity_used,
                            unit_cost_snapshot,
                            total_cost
                        )
                        VALUES (%s, %s, %s, %s, %s);
                    """, (
                        order_detail_id,
                        ingredient_id,
                        quantity_used,
                        unit_cost,
                        total_cost
                    ))

            # 8. Deduct stock and record inventory transactions
            for ingredient_id, quantity_needed in required_stock.items():

                stock_before = ingredients[ingredient_id]["stock"]

                stock_after = stock_before - quantity_needed

                cursor.execute("""
                    UPDATE ingredients
                    SET current_stock = %s
                    WHERE ingredient_id = %s;
                """, (stock_after, ingredient_id))

                cursor.execute("""
                    INSERT INTO inventory_transactions (
                        ingredient_id,
                        transaction_type,
                        quantity_change,
                        stock_before,
                        stock_after,
                        reference_id,
                        reason
                    )
                    VALUES (
                        %s,
                        'Sale',
                        %s,
                        %s,
                        %s,
                        %s,
                        %s
                    );
                """, (
                    ingredient_id,
                    -quantity_needed,
                    stock_before,
                    stock_after,
                    order_id,
                    f"Sale for Order #{order_id}"
                ))

        # 9. Commit the entire order
        connection.commit()

        # Clear cart only after successful commit
        session.pop("pos_cart", None)

        flash(
            f"Order #{order_id} completed successfully!",
            "success"
        )

        return redirect(url_for("pos"))

    except ValueError as error:

        connection.rollback()

        flash(str(error), "error")

        return redirect(url_for("pos"))

    except Exception as error:

        connection.rollback()

        print("Checkout error:", error)

        flash(
            "Checkout failed. No order or stock changes were saved. "
            "Please check the Flask terminal.",
            "error"
        )

        return redirect(url_for("pos"))

    finally:
        connection.close()




@app.route("/sales")
def sales():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    o.order_id,
                    o.order_date,
                    o.total_amount,
                    o.payment_method,
                    o.status,

                    CASE
                        WHEN o.status = 'Cancelled' THEN 'Cancelled'
                        ELSE o.delivery_status
                    END AS delivery_status,

                    COUNT(od.order_detail_id) AS product_lines,
                    COALESCE(SUM(od.quantity), 0) AS total_items

                FROM orders o

                LEFT JOIN order_details od
                    ON o.order_id = od.order_id

                GROUP BY
                    o.order_id,
                    o.order_date,
                    o.total_amount,
                    o.payment_method,
                    o.status,
                    o.delivery_status

                ORDER BY
                    o.order_date DESC,
                    o.order_id DESC;
            """)

            orders = cursor.fetchall()

        return render_template(
            "sales.html",
            orders=orders
        )

    finally:
        connection.close()


@app.route("/sales/<int:order_id>")
def sale_details(order_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 1. Retrieve order information
            cursor.execute("""
                SELECT
                    order_id,
                    order_date,
                    total_amount,
                    payment_method,
                    status,
                    cancellation_reason,
                    delivery_status,
                    refund_decision,
                    no_refund_reason
                FROM orders
                WHERE order_id = %s;
            """, (order_id,))

            order = cursor.fetchone()

            if not order:
                flash("Order not found.", "error")
                return redirect(url_for("sales"))

            # 2. Retrieve products included in the order
            cursor.execute("""
                SELECT
                    od.order_detail_id,
                    p.product_name,
                    od.quantity,
                    od.unit_price,
                    od.line_total
                FROM order_details od
                JOIN products p
                    ON od.product_id = p.product_id
                WHERE od.order_id = %s
                ORDER BY od.order_detail_id;
            """, (order_id,))

            order_items = cursor.fetchall()

            # 3. Retrieve ingredient consumption records
            cursor.execute("""
                SELECT
                    od.order_detail_id,
                    i.ingredient_name,
                    i.unit,
                    u.quantity_used,
                    u.unit_cost_snapshot,
                    u.total_cost
                FROM order_ingredient_usage u
                JOIN order_details od
                    ON u.order_detail_id = od.order_detail_id
                JOIN ingredients i
                    ON u.ingredient_id = i.ingredient_id
                WHERE od.order_id = %s
                ORDER BY od.order_detail_id, i.ingredient_name;
            """, (order_id,))

            ingredient_usage = cursor.fetchall()

            # 4. Retrieve refund information
            cursor.execute("""
                SELECT
                    refund_id,
                    refund_amount,
                    refund_method,
                    refund_status,
                    refund_date,
                    notes
                FROM refunds
                WHERE order_id = %s;
            """, (order_id,))

            refund = cursor.fetchone()

        return render_template(
            "sale_details.html",
            order=order,
            order_items=order_items,
            ingredient_usage=ingredient_usage,
            refund=refund
        )

    finally:
        connection.close()





@app.route("/sales/<int:order_id>/cancel", methods=["POST"])
@role_required("Administrator", "Staff")
def cancel_sale(order_id):

    cancellation_reason = request.form.get(
        "cancellation_reason", ""
    ).strip()

    refund_decision = request.form.get(
        "refund_decision", ""
    ).strip()

    no_refund_reason = request.form.get(
        "no_refund_reason", ""
    ).strip()

    # 1. Validate cancellation reason
    if not cancellation_reason:
        flash("Please provide a cancellation reason.", "error")
        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    if len(cancellation_reason) > 500:
        flash(
            "Cancellation reason cannot exceed 500 characters.",
            "error"
        )
        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    # 2. Validate refund decision
    if refund_decision not in (
        "Refund Required",
        "No Refund Required"
    ):
        flash("Please select a valid refund decision.", "error")
        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    if refund_decision == "No Refund Required":

        if not no_refund_reason:
            flash(
                "Please explain why no refund is required.",
                "error"
            )
            return redirect(
                url_for("sale_details", order_id=order_id)
            )

        if len(no_refund_reason) > 500:
            flash(
                "No-refund explanation cannot exceed 500 characters.",
                "error"
            )
            return redirect(
                url_for("sale_details", order_id=order_id)
            )

    else:
        no_refund_reason = None

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 3. Lock the order and retrieve payment information
            cursor.execute("""
                SELECT
                    status,
                    delivery_status,
                    total_amount,
                    payment_method
                FROM orders
                WHERE order_id = %s
                FOR UPDATE;
            """, (order_id,))

            order = cursor.fetchone()

            if not order:
                raise ValueError("Order not found.")

            if order[0] != "Completed":
                raise ValueError(
                    "Only completed orders can be cancelled."
                )

            if order[1] == "Delivered":
                raise ValueError(
                    "Delivered orders cannot be cancelled."
                )

            total_amount = order[2]
            payment_method = order[3]

            # 4. Check whether a refund already exists
            cursor.execute("""
                SELECT refund_id
                FROM refunds
                WHERE order_id = %s;
            """, (order_id,))

            existing_refund = cursor.fetchone()

            if existing_refund:
                raise ValueError(
                    "A refund record already exists for this order."
                )

            if refund_decision == "Refund Required":

                if total_amount is None or total_amount <= 0:
                    raise ValueError(
                        "This order does not have a refundable amount."
                    )

                if not payment_method:
                    raise ValueError(
                        "The original payment method could not be found."
                    )

            # 5. Get exact ingredient quantities used by this order
            cursor.execute("""
                SELECT
                    u.ingredient_id,
                    SUM(u.quantity_used) AS total_quantity
                FROM order_ingredient_usage u
                JOIN order_details od
                    ON u.order_detail_id = od.order_detail_id
                WHERE od.order_id = %s
                GROUP BY u.ingredient_id
                ORDER BY u.ingredient_id;
            """, (order_id,))

            ingredient_usage = cursor.fetchall()

            if not ingredient_usage:
                raise ValueError(
                    "No ingredient usage records were found. "
                    "The order was not cancelled."
                )

            # 6. Lock all affected ingredient records
            ingredient_ids = [
                item[0] for item in ingredient_usage
            ]

            cursor.execute("""
                SELECT ingredient_id, current_stock
                FROM ingredients
                WHERE ingredient_id = ANY(%s)
                ORDER BY ingredient_id
                FOR UPDATE;
            """, (ingredient_ids,))

            locked_ingredients = cursor.fetchall()

            stock_map = {
                item[0]: item[1]
                for item in locked_ingredients
            }

            if len(stock_map) != len(ingredient_ids):
                raise ValueError(
                    "One or more ingredients could not be found."
                )

            # 7. Restore stock and record reversal transactions
            for ingredient_id, quantity_used in ingredient_usage:

                stock_before = stock_map[ingredient_id]
                stock_after = stock_before + quantity_used

                cursor.execute("""
                    UPDATE ingredients
                    SET current_stock = %s
                    WHERE ingredient_id = %s;
                """, (stock_after, ingredient_id))

                cursor.execute("""
                    INSERT INTO inventory_transactions (
                        ingredient_id,
                        transaction_type,
                        quantity_change,
                        stock_before,
                        stock_after,
                        reference_id,
                        reason
                    )
                    VALUES (
                        %s,
                        'Sale Reversal',
                        %s,
                        %s,
                        %s,
                        %s,
                        %s
                    );
                """, (
                    ingredient_id,
                    quantity_used,
                    stock_before,
                    stock_after,
                    order_id,
                    f"Cancellation of Order #{order_id}: "
                    f"{cancellation_reason}"
                ))

            # 8. Create pending refund if required
            if refund_decision == "Refund Required":

                cursor.execute("""
                    INSERT INTO refunds (
                        order_id,
                        refund_amount,
                        refund_method,
                        refund_status,
                        notes
                    )
                    VALUES (%s, %s, %s, 'Pending', NULL);
                """, (
                    order_id,
                    total_amount,
                    payment_method
                ))

            # 9. Update order cancellation and refund decision
            cursor.execute("""
                UPDATE orders
                SET
                    status = 'Cancelled',
                    cancellation_reason = %s,
                    cancelled_at = CURRENT_TIMESTAMP,
                    cancelled_by = %s,
                    refund_decision = %s,
                    no_refund_reason = %s
                WHERE order_id = %s
                  AND status = 'Completed';
            """, (
                cancellation_reason,
                session.get("user_id"),
                refund_decision,
                no_refund_reason,
                order_id
            ))

            if cursor.rowcount != 1:
                raise ValueError(
                    "The order status could not be updated."
                )

        # 10. Save all changes together
        connection.commit()

        if refund_decision == "Refund Required":
            flash(
                "Order cancelled, ingredient stock restored, "
                "and pending refund created successfully.",
                "success"
            )
        else:
            flash(
                "Order cancelled and ingredient stock restored. "
                "No-refund decision recorded successfully.",
                "success"
            )

        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    except ValueError as error:
        connection.rollback()
        flash(str(error), "error")

    except Exception as error:
        connection.rollback()
        print("Order cancellation error:", error)

        flash(
            "An unexpected error occurred while cancelling the order.",
            "error"
        )

    finally:
        connection.close()

    return redirect(
        url_for("sale_details", order_id=order_id)
    )






@app.route("/sales/<int:order_id>/refund", methods=["POST"])
@role_required("Administrator", "Staff")
def create_refund(order_id):

    notes = request.form.get("notes", "").strip()

    if len(notes) > 500:
        flash("Refund notes cannot exceed 500 characters.", "error")
        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 1. Lock the order and retrieve its delivery status
            cursor.execute("""
                SELECT
                    status,
                    total_amount,
                    payment_method,
                    delivery_status
                FROM orders
                WHERE order_id = %s
                FOR UPDATE;
            """, (order_id,))

            order = cursor.fetchone()

            if not order:
                raise ValueError("Order not found.")

            # 2. Only cancelled orders can be refunded
            if order[0] != "Cancelled":
                raise ValueError(
                    "Only cancelled orders can be refunded."
                )

            # 3. Delivered orders cannot be refunded
            if order[3] == "Delivered":
                raise ValueError(
                    "Delivered orders cannot be refunded."
                )

            if order[1] <= 0:
                raise ValueError(
                    "This order does not have a refundable amount."
                )

            # 4. Check whether a refund already exists
            cursor.execute("""
                SELECT refund_id
                FROM refunds
                WHERE order_id = %s;
            """, (order_id,))

            existing_refund = cursor.fetchone()

            if existing_refund:
                raise ValueError(
                    "A refund record already exists for this order."
                )

            # 5. Create pending refund
            cursor.execute("""
                INSERT INTO refunds (
                    order_id,
                    refund_amount,
                    refund_method,
                    refund_status,
                    notes
                )
                VALUES (%s, %s, %s, 'Pending', %s);
            """, (
                order_id,
                order[1],
                order[2],
                notes if notes else None
            ))

        connection.commit()

        flash(
            "Pending refund created successfully.",
            "success"
        )

        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    except ValueError as error:

        connection.rollback()
        flash(str(error), "error")

    except Exception as error:

        connection.rollback()
        print("Refund creation error:", error)

        flash(
            "An unexpected error occurred while creating the refund.",
            "error"
        )

    finally:
        connection.close()

    return redirect(
        url_for("sale_details", order_id=order_id)
    )



@app.route("/sales/<int:order_id>/refund/complete", methods=["POST"])
@role_required("Administrator", "Staff")
def complete_refund(order_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 1. Lock the order and check its status
            cursor.execute("""
                SELECT status, delivery_status
                FROM orders
                WHERE order_id = %s
                FOR UPDATE;
            """, (order_id,))

            order = cursor.fetchone()

            if not order:
                raise ValueError("Order not found.")

            if order[0] != "Cancelled":
                raise ValueError(
                    "Only cancelled orders can have their refunds completed."
                )

            if order[1] == "Delivered":
                raise ValueError(
                    "Refunds cannot be completed for delivered orders."
                )

            # 2. Lock the refund record
            cursor.execute("""
                SELECT refund_id, refund_status
                FROM refunds
                WHERE order_id = %s
                FOR UPDATE;
            """, (order_id,))

            refund = cursor.fetchone()

            if not refund:
                raise ValueError("Refund record not found.")

            if refund[1] != "Pending":
                raise ValueError(
                    "This refund has already been completed."
                )

            # 3. Mark refund as completed
            cursor.execute("""
                UPDATE refunds
                SET
                    refund_status = 'Refunded',
                    refund_date = CURRENT_TIMESTAMP
                WHERE order_id = %s
                  AND refund_status = 'Pending';
            """, (order_id,))

            if cursor.rowcount != 1:
                raise ValueError(
                    "Refund could not be completed."
                )

        connection.commit()

        flash(
            "Refund marked as completed successfully.",
            "success"
        )

        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    except ValueError as error:

        connection.rollback()
        flash(str(error), "error")

    except Exception as error:

        connection.rollback()
        print("Refund completion error:", error)

        flash(
            "An unexpected error occurred while completing the refund.",
            "error"
        )

    finally:
        connection.close()

    return redirect(
        url_for("sale_details", order_id=order_id)
    )


@app.route("/sales/<int:order_id>/deliver", methods=["POST"])
def mark_order_delivered(order_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 1. Lock the order
            cursor.execute("""
                SELECT status, delivery_status
                FROM orders
                WHERE order_id = %s
                FOR UPDATE;
            """, (order_id,))

            order = cursor.fetchone()

            if not order:
                raise ValueError("Order not found.")

            # 2. Only completed orders can be delivered
            if order[0] != "Completed":
                raise ValueError(
                    "Cancelled orders cannot be marked as delivered."
                )

            # 3. Prevent duplicate delivery
            if order[1] == "Delivered":
                raise ValueError(
                    "This order has already been delivered."
                )

            # 4. Update delivery status
            cursor.execute("""
                UPDATE orders
                SET delivery_status = 'Delivered'
                WHERE order_id = %s
                  AND status = 'Completed'
                  AND delivery_status = 'Pending';
            """, (order_id,))

            if cursor.rowcount != 1:
                raise ValueError(
                    "Delivery status could not be updated."
                )

        connection.commit()

        flash(
            "Order marked as delivered successfully.",
            "success"
        )

        return redirect(
            url_for("sale_details", order_id=order_id)
        )

    except ValueError as error:

        connection.rollback()
        flash(str(error), "error")

    except Exception as error:

        connection.rollback()
        print("Delivery update error:", error)

        flash(
            "An unexpected error occurred while updating delivery status.",
            "error"
        )

    finally:
        connection.close()

    return redirect(
        url_for("sale_details", order_id=order_id)
    )



@app.route("/inventory")
def inventory():

    ingredient_filter = request.args.get("ingredient", "").strip()
    type_filter = request.args.get("transaction_type", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    allowed_types = [
        "Purchase",
        "Sale",
        "Wastage",
        "Adjustment Increase",
        "Adjustment Decrease",
        "Sale Reversal",
        "Purchase Reversal"
    ]

    if type_filter not in allowed_types:
        type_filter = ""

    if ingredient_filter and not ingredient_filter.isdigit():
        ingredient_filter = ""

    if start_date:
        try:
            from datetime import date
            date.fromisoformat(start_date)
        except ValueError:
            start_date = ""

    if end_date:
        try:
            from datetime import date
            date.fromisoformat(end_date)
        except ValueError:
            end_date = ""

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Retrieve ingredients for the filter dropdown
            cursor.execute("""
                SELECT ingredient_id, ingredient_name
                FROM ingredients
                ORDER BY ingredient_name;
            """)

            ingredients = cursor.fetchall()

            # Build transaction filters
            conditions = []
            params = []

            if ingredient_filter:
                conditions.append("it.ingredient_id = %s")
                params.append(int(ingredient_filter))

            if type_filter:
                conditions.append("it.transaction_type = %s")
                params.append(type_filter)

            if start_date:
                conditions.append("it.transaction_date::date >= %s::date")
                params.append(start_date)

            if end_date:
                conditions.append("it.transaction_date::date <= %s::date")
                params.append(end_date)

            where_clause = ""

            if conditions:
                where_clause = "WHERE " + " AND ".join(conditions)

            cursor.execute(f"""
                SELECT
                    it.transaction_id,
                    it.transaction_date,
                    i.ingredient_name,
                    i.unit,
                    it.transaction_type,
                    it.quantity_change,
                    it.stock_before,
                    it.stock_after,
                    it.reference_id,
                    it.reason,
                    COALESCE(u.full_name, 'Not recorded') AS performed_by

                FROM inventory_transactions it

                JOIN ingredients i
                    ON it.ingredient_id = i.ingredient_id

                LEFT JOIN users u
                    ON it.performed_by = u.user_id

                {where_clause}

                ORDER BY
                    it.transaction_date DESC,
                    it.transaction_id DESC;
            """, params)

            transactions = cursor.fetchall()

        return render_template(
            "inventory.html",
            transactions=transactions,
            ingredients=ingredients,
            ingredient_filter=ingredient_filter,
            type_filter=type_filter,
            start_date=start_date,
            end_date=end_date
        )

    finally:
        connection.close()


@app.route("/inventory/adjust", methods=["POST"])
def adjust_inventory():

    ingredient_id = request.form.get("ingredient_id", "").strip()
    transaction_type = request.form.get("transaction_type", "").strip()
    quantity_input = request.form.get("quantity", "").strip()
    reason = request.form.get("reason", "").strip()

    allowed_types = [
        "Wastage",
        "Adjustment Increase",
        "Adjustment Decrease"
    ]

    connection = get_db_connection()

    try:

        # Validate ingredient ID
        if not ingredient_id.isdigit():
            raise ValueError("Please select a valid ingredient.")

        # Validate transaction type
        if transaction_type not in allowed_types:
            raise ValueError("Invalid adjustment type.")

        # Validate quantity
        try:
            quantity = Decimal(quantity_input)
        except (InvalidOperation, ValueError):
            raise ValueError("Please enter a valid quantity.")

        if not quantity.is_finite() or quantity <= 0:
            raise ValueError("Quantity must be greater than zero.")

        # Validate reason
        if not reason:
            raise ValueError("Please provide a reason for this adjustment.")

        with connection.cursor() as cursor:

            # Lock ingredient row to prevent simultaneous stock changes
            cursor.execute("""
                SELECT
                    ingredient_name,
                    current_stock,
                    is_active
                FROM ingredients
                WHERE ingredient_id = %s
                FOR UPDATE;
            """, (int(ingredient_id),))

            ingredient = cursor.fetchone()

            if not ingredient:
                raise ValueError("Ingredient not found.")

            if not ingredient[2]:
                raise ValueError("Inactive ingredients cannot be adjusted.")

            ingredient_name = ingredient[0]
            stock_before = ingredient[1]

            # Determine stock change
            if transaction_type == "Adjustment Increase":
                quantity_change = quantity

            else:
                quantity_change = -quantity

            stock_after = stock_before + quantity_change

            # Prevent negative stock
            if stock_after < 0:
                raise ValueError(
                    f"Insufficient stock for {ingredient_name}. "
                    f"Available stock: {stock_before}."
                )

            # Update ingredient stock
            cursor.execute("""
                UPDATE ingredients
                SET current_stock = %s
                WHERE ingredient_id = %s;
            """, (stock_after, int(ingredient_id)))

            # Record inventory transaction
            cursor.execute("""
                INSERT INTO inventory_transactions (
                    ingredient_id,
                    transaction_type,
                    quantity_change,
                    stock_before,
                    stock_after,
                    reason
                )
                VALUES (%s, %s, %s, %s, %s, %s);
            """, (
                int(ingredient_id),
                transaction_type,
                quantity_change,
                stock_before,
                stock_after,
                reason
            ))

        connection.commit()

        flash(
            f"{transaction_type} recorded successfully for {ingredient_name}.",
            "success"
        )

    except ValueError as error:
        connection.rollback()
        flash(str(error), "error")

    except Exception as error:
        connection.rollback()
        print("Inventory adjustment error:", error)
        flash(
            "An unexpected error occurred while adjusting inventory.",
            "error"
        )

    finally:
        connection.close()

    return redirect(url_for("inventory"))





# =====================================
# PREDICTION AND INSIGHTS
# =====================================



@app.route("/predictions")
@login_required
def predictions():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # 1. Check historical sales data
            cursor.execute("""
                SELECT
                    COUNT(DISTINCT order_date::date)
                FROM orders
                WHERE status = 'Completed'
                  AND order_date >= CURRENT_DATE - INTERVAL '28 days'
                  AND order_date < CURRENT_DATE;
            """)

            active_sales_days = cursor.fetchone()[0]

            # 2. Get product sales grouped by weekday
            cursor.execute("""
                SELECT
                    p.product_id,
                    p.product_name,
                    p.selling_price,
                    EXTRACT(DOW FROM o.order_date)::INTEGER
                        AS weekday,
                    COALESCE(SUM(od.quantity), 0)
                        AS total_quantity

                FROM products p

                LEFT JOIN order_details od
                    ON p.product_id = od.product_id

                LEFT JOIN orders o
                    ON od.order_id = o.order_id
                    AND o.status = 'Completed'
                    AND o.order_date >= CURRENT_DATE - INTERVAL '28 days'
                    AND o.order_date < CURRENT_DATE

                WHERE p.is_active = TRUE

                GROUP BY
                    p.product_id,
                    p.product_name,
                    p.selling_price,
                    EXTRACT(DOW FROM o.order_date)

                ORDER BY p.product_name;
            """)

            sales_rows = cursor.fetchall()

            # Prepare product history
            product_history = {}

            for row in sales_rows:

                product_id = row[0]

                if product_id not in product_history:
                    product_history[product_id] = {
                        "name": row[1],
                        "price": Decimal(str(row[2])),
                        "weekday_sales": {}
                    }

                if row[3] is not None:
                    product_history[product_id]["weekday_sales"][row[3]] = (
                        Decimal(str(row[4]))
                    )

            # 3. Generate the next seven days of predictions
            forecast_dates = [
                date.today() + timedelta(days=day)
                for day in range(1, 8)
            ]

            daily_forecasts = []

            product_totals = {
                product_id: Decimal("0")
                for product_id in product_history
            }

            for forecast_date in forecast_dates:

                # PostgreSQL: Sunday = 0
                weekday = (forecast_date.weekday() + 1) % 7

                daily_revenue = Decimal("0")
                daily_units = Decimal("0")

                for product_id, product in product_history.items():

                    historical_units = product["weekday_sales"].get(
                        weekday,
                        Decimal("0")
                    )

                    # Four occurrences of each weekday in 28 days
                    expected_units = historical_units / Decimal("4")

                    expected_revenue = (
                        expected_units * product["price"]
                    )

                    product_totals[product_id] += expected_units

                    daily_units += expected_units
                    daily_revenue += expected_revenue

                daily_forecasts.append({
                    "date": forecast_date,
                    "units": daily_units.quantize(Decimal("0.01")),
                    "revenue": daily_revenue.quantize(Decimal("0.01"))
                })

            # 4. Prepare product demand predictions
            product_forecasts = []

            for product_id, product in product_history.items():

                expected_units = product_totals[product_id]

                product_forecasts.append({
                    "product_id": product_id,
                    "product_name": product["name"],
                    "expected_units": expected_units.quantize(
                        Decimal("0.01")
                    ),
                    "expected_revenue": (
                        expected_units * product["price"]
                    ).quantize(Decimal("0.01"))
                })

            product_forecasts.sort(
                key=lambda item: item["expected_units"],
                reverse=True
            )

            # 5. Calculate expected ingredient consumption
            cursor.execute("""
                SELECT
                    i.ingredient_id,
                    i.ingredient_name,
                    i.unit,
                    i.current_stock,
                    i.minimum_stock,
                    i.maximum_stock,
                    active_recipes.product_id,
                    active_recipes.quantity_required

                FROM ingredients i

                LEFT JOIN (
                    SELECT
                        r.ingredient_id,
                        r.product_id,
                        r.quantity_required

                    FROM recipes r

                    INNER JOIN products p
                        ON r.product_id = p.product_id

                    WHERE p.is_active = TRUE

                ) AS active_recipes
                    ON i.ingredient_id = active_recipes.ingredient_id

                WHERE i.is_active = TRUE

                ORDER BY i.ingredient_name;
            """)

            ingredient_rows = cursor.fetchall()

            ingredient_map = {}

            for row in ingredient_rows:

                ingredient_id = row[0]

                if ingredient_id not in ingredient_map:
                    ingredient_map[ingredient_id] = {
                        "name": row[1],
                        "unit": row[2],
                        "stock": Decimal(str(row[3])),
                        "minimum": Decimal(str(row[4])),
                        "maximum": (
                            Decimal(str(row[5]))
                            if row[5] is not None else None
                        ),
                        "expected_usage": Decimal("0")
                    }

                product_id = row[6]
                recipe_quantity = row[7]

                if (
                    product_id is not None
                    and recipe_quantity is not None
                ):
                    expected_product_units = product_totals.get(
                        product_id,
                        Decimal("0")
                    )

                    ingredient_map[ingredient_id]["expected_usage"] += (
                        expected_product_units
                        * Decimal(str(recipe_quantity))
                    )

            # 6. Prepare restocking suggestions
            ingredient_forecasts = []

            for ingredient in ingredient_map.values():

                required_stock = (
                    ingredient["expected_usage"]
                    + ingredient["minimum"]
                )

                suggested_order = max(
                    Decimal("0"),
                    required_stock - ingredient["stock"]
                )

                if ingredient["maximum"] is not None:
                    suggested_order = min(
                        suggested_order,
                        max(
                            Decimal("0"),
                            ingredient["maximum"] - ingredient["stock"]
                        )
                    )

                # Calculate projected stock after expected usage
                projected_stock = (
                    ingredient["stock"]
                    - ingredient["expected_usage"]
                )

                ingredient_forecasts.append({
                    "ingredient_name": ingredient["name"],
                    "unit": ingredient["unit"],
                    "current_stock": ingredient["stock"],
                    "minimum_stock": ingredient["minimum"],
                    "expected_usage": ingredient["expected_usage"].quantize(
                        Decimal("0.01")
                    ),
                    "projected_stock": projected_stock.quantize(
                        Decimal("0.01")
                    ),
                    "suggested_order": suggested_order.quantize(
                        Decimal("0.01")
                    )
                })

            ingredient_forecasts.sort(
                key=lambda item: item["suggested_order"],
                reverse=True
            )

            # 7. Calculate overall forecast
            total_expected_revenue = sum(
                (item["revenue"] for item in daily_forecasts),
                Decimal("0")
            )

            total_expected_units = sum(
                (item["units"] for item in daily_forecasts),
                Decimal("0")
            )

            # 8. Assess historical data availability
            if active_sales_days >= 20:
                data_status = "Good"
            elif active_sales_days >= 8:
                data_status = "Limited"
            else:
                data_status = "Insufficient"

        return render_template(
            "predictions.html",
            daily_forecasts=daily_forecasts,
            product_forecasts=product_forecasts,
            ingredient_forecasts=ingredient_forecasts,
            total_expected_revenue=total_expected_revenue,
            total_expected_units=total_expected_units,
            active_sales_days=active_sales_days,
            data_status=data_status
        )

    except Exception as error:

        connection.rollback()

        print("Prediction error:", repr(error))

        flash(
            "Unable to generate predictions. Check the server terminal.",
            "error"
        )

        return redirect(url_for("dashboard"))

    finally:
        connection.close()






@app.route("/analytics")
@login_required
def analytics():

    # Get filter values
    period = request.args.get("period", "daily").strip()
    start_date_input = request.args.get("start_date", "").strip()
    end_date_input = request.args.get("end_date", "").strip()

    # Allowed analysis periods
    period_options = {
        "daily": "day",
        "weekly": "week",
        "monthly": "month"
    }

    if period not in period_options:
        period = "daily"

    granularity = period_options[period]

    # Validate dates
    try:
        start_date = (
            date.fromisoformat(start_date_input)
            if start_date_input else None
        )

        end_date = (
            date.fromisoformat(end_date_input)
            if end_date_input else None
        )

        if start_date and end_date and start_date > end_date:
            raise ValueError("Start date cannot be after end date.")

    except ValueError as error:
        flash(str(error) or "Invalid date format.", "error")
        return redirect(url_for("analytics"))

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # =====================================
            # 1. SALES ANALYSIS
            # =====================================

            query = f"""
                SELECT
                    DATE_TRUNC(
                        '{granularity}',
                        o.order_date
                    )::date AS period_start,

                    COALESCE(SUM(o.total_amount), 0) AS revenue,

                    COUNT(o.order_id) AS order_count

                FROM orders o

                WHERE (
                    o.status = 'Completed'
                    OR (
                        o.status = 'Cancelled'
                        AND (
                            o.refund_decision = 'No Refund Required'
                            OR (
                                o.refund_decision = 'Refund Required'
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM refunds r
                                    WHERE r.order_id = o.order_id
                                    AND r.refund_status = 'Refunded'
                                )
                            )
                        )
                    )
                )
            """

            parameters = []

            if start_date:
                query += " AND o.order_date >= %s"
                parameters.append(start_date)

            if end_date:
                query += " AND o.order_date < (%s + INTERVAL '1 day')"
                parameters.append(end_date)

            query += """
                GROUP BY period_start
                ORDER BY period_start;
            """

            cursor.execute(query, tuple(parameters))
            sales_data = cursor.fetchall()

            # =====================================
            # 2. PRODUCT PERFORMANCE
            # =====================================

            product_query = """
                SELECT
                    p.product_name,
                    COALESCE(SUM(od.quantity), 0) AS total_quantity,
                    COUNT(DISTINCT o.order_id) AS order_count,
                    COALESCE(SUM(od.line_total), 0) AS revenue

                FROM orders o

                JOIN order_details od
                    ON o.order_id = od.order_id

                JOIN products p
                    ON od.product_id = p.product_id

                WHERE (
                    o.status = 'Completed'
                    OR (
                        o.status = 'Cancelled'
                        AND (
                            o.refund_decision = 'No Refund Required'
                            OR (
                                o.refund_decision = 'Refund Required'
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM refunds r
                                    WHERE r.order_id = o.order_id
                                    AND r.refund_status = 'Refunded'
                                )
                            )
                        )
                    )
                )
            """

            product_parameters = []

            if start_date:
                product_query += " AND o.order_date >= %s"
                product_parameters.append(start_date)

            if end_date:
                product_query += " AND o.order_date < (%s + INTERVAL '1 day')"
                product_parameters.append(end_date)

            product_query += """
                GROUP BY p.product_id, p.product_name
                ORDER BY revenue DESC;
            """

            cursor.execute(
                product_query,
                tuple(product_parameters)
            )

            product_data = cursor.fetchall()

            # =====================================
            # 3. INGREDIENT CONSUMPTION
            # =====================================

            ingredient_query = """
                SELECT
                    i.ingredient_name,
                    i.unit,
                    COALESCE(SUM(oiu.quantity_used), 0) AS total_consumed,
                    COALESCE(SUM(oiu.total_cost), 0) AS total_cost

                FROM orders o

                JOIN order_details od
                    ON o.order_id = od.order_id

                JOIN order_ingredient_usage oiu
                    ON od.order_detail_id = oiu.order_detail_id

                JOIN ingredients i
                    ON oiu.ingredient_id = i.ingredient_id

                WHERE o.status = 'Completed'
            """

            ingredient_parameters = []

            if start_date:
                ingredient_query += " AND o.order_date >= %s"
                ingredient_parameters.append(start_date)

            if end_date:
                ingredient_query += " AND o.order_date < (%s + INTERVAL '1 day')"
                ingredient_parameters.append(end_date)

            ingredient_query += """
                GROUP BY i.ingredient_id, i.ingredient_name, i.unit
                ORDER BY total_consumed DESC;
            """

            cursor.execute(
                ingredient_query,
                tuple(ingredient_parameters)
            )

            ingredient_data = cursor.fetchall()

            # =====================================
            # 4. PURCHASE ANALYSIS
            # =====================================

            purchase_query = """
                SELECT
                    s.supplier_name,
                    COUNT(DISTINCT pu.purchase_id) AS purchase_count,
                    COALESCE(SUM(pd.quantity), 0) AS total_quantity,
                    COALESCE(SUM(pd.line_total), 0) AS total_spending

                FROM purchases pu

                JOIN suppliers s
                    ON pu.supplier_id = s.supplier_id

                JOIN purchase_details pd
                    ON pu.purchase_id = pd.purchase_id

                WHERE pu.status = 'Received'
            """

            purchase_parameters = []

            if start_date:
                purchase_query += " AND pu.purchase_date >= %s"
                purchase_parameters.append(start_date)

            if end_date:
                purchase_query += " AND pu.purchase_date < (%s + INTERVAL '1 day')"
                purchase_parameters.append(end_date)

            purchase_query += """
                GROUP BY s.supplier_id, s.supplier_name
                ORDER BY total_spending DESC;
            """

            cursor.execute(
                purchase_query,
                tuple(purchase_parameters)
            )

            purchase_data = cursor.fetchall()

            # =====================================
            # 5. PROFIT ANALYSIS
            # =====================================

            profit_query = """
                WITH revenue AS (
                    SELECT
                        COALESCE(SUM(o.total_amount), 0) AS total_revenue

                    FROM orders o

                    WHERE (
                        o.status = 'Completed'
                        OR (
                            o.status = 'Cancelled'
                            AND (
                                o.refund_decision = 'No Refund Required'
                                OR (
                                    o.refund_decision = 'Refund Required'
                                    AND NOT EXISTS (
                                        SELECT 1
                                        FROM refunds r
                                        WHERE r.order_id = o.order_id
                                        AND r.refund_status = 'Refunded'
                                    )
                                )
                            )
                        )
                    )
            """

            revenue_parameters = []

            if start_date:
                profit_query += " AND o.order_date >= %s"
                revenue_parameters.append(start_date)

            if end_date:
                profit_query += " AND o.order_date < (%s + INTERVAL '1 day')"
                revenue_parameters.append(end_date)

            profit_query += """
                ),

                ingredient_cost AS (
                    SELECT
                        COALESCE(SUM(oiu.total_cost), 0) AS total_cost

                    FROM orders o

                    JOIN order_details od
                        ON o.order_id = od.order_id

                    JOIN order_ingredient_usage oiu
                        ON od.order_detail_id = oiu.order_detail_id

                    WHERE o.status = 'Completed'
            """

            cost_parameters = []

            if start_date:
                profit_query += " AND o.order_date >= %s"
                cost_parameters.append(start_date)

            if end_date:
                profit_query += " AND o.order_date < (%s + INTERVAL '1 day')"
                cost_parameters.append(end_date)

            profit_query += """
                )

                SELECT
                    revenue.total_revenue,
                    ingredient_cost.total_cost,

                    revenue.total_revenue
                    - ingredient_cost.total_cost AS gross_profit

                FROM revenue
                CROSS JOIN ingredient_cost;
            """

            cursor.execute(
                profit_query,
                tuple(revenue_parameters + cost_parameters)
            )

            profit_data = cursor.fetchone()

            # =====================================
            # 6. INVENTORY INSIGHTS
            # =====================================

            inventory_query = """
                SELECT
                    i.ingredient_name,
                    i.current_stock,
                    i.unit,
                    i.minimum_stock,

                    (
                        i.current_stock * i.default_unit_cost
                    ) AS stock_value,

                    i.is_active,

                    CASE
                        WHEN i.current_stock <= i.minimum_stock
                        THEN 'Low Stock'
                        ELSE 'In Stock'
                    END AS stock_status

                FROM ingredients i

                WHERE i.is_active = TRUE

                ORDER BY
                    CASE
                        WHEN i.current_stock <= i.minimum_stock
                        THEN 0
                        ELSE 1
                    END,
                    i.ingredient_name;
            """

            cursor.execute(inventory_query)
            inventory_data = cursor.fetchall()

            # =====================================
            # 7. INVENTORY MOVEMENT SUMMARY
            # =====================================

            movement_query = """
                SELECT
                    transaction_type,
                    COUNT(*) AS transaction_count

                FROM inventory_transactions

                WHERE 1 = 1
            """

            movement_parameters = []

            if start_date:
                movement_query += " AND transaction_date >= %s"
                movement_parameters.append(start_date)

            if end_date:
                movement_query += """
                    AND transaction_date < (%s + INTERVAL '1 day')
                """
                movement_parameters.append(end_date)

            movement_query += """
                GROUP BY transaction_type
                ORDER BY transaction_type;
            """

            cursor.execute(
                movement_query,
                tuple(movement_parameters)
            )

            movement_data = cursor.fetchall()

            # =====================================
            # DIAGNOSTIC OUTPUT
            # =====================================

            print("Analytics period:", period)
            print("Analytics sales:", sales_data)
            print("Analytics products:", product_data)
            print("Analytics ingredients:", ingredient_data)
            print("Analytics purchases:", purchase_data)
            print("Analytics profit:", profit_data)
            print("Analytics inventory:", inventory_data)
            print("Analytics movements:", movement_data)

        return render_template(
            "analytics.html",
            sales_data=sales_data,
            product_data=product_data,
            ingredient_data=ingredient_data,
            purchase_data=purchase_data,
            profit_data=profit_data,
            inventory_data=inventory_data,
            movement_data=movement_data,
            period=period,
            start_date=start_date_input,
            end_date=end_date_input
        )

    except Exception as error:
        connection.rollback()

        print("Analytics error:", repr(error))

        flash(
            "Unable to load analytics. Check the server terminal.",
            "error"
        )

        return render_template(
            "analytics.html",
            sales_data=[],
            product_data=[],
            ingredient_data=[],
            purchase_data=[],
            profit_data=(0, 0, 0),
            inventory_data=[],
            movement_data=[],
            period=period,
            start_date=start_date_input,
            end_date=end_date_input
        )

    finally:
        connection.close()


@app.route("/logout", methods=["POST"])
def logout():

    session.clear()

    flash("You have been logged out successfully.", "success")

    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():

    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter your username and password.", "error")
            return redirect(url_for("login"))

        connection = get_db_connection()

        try:
            with connection.cursor() as cursor:

                cursor.execute("""
                    SELECT user_id, full_name, username,
                           password_hash, role, is_active
                    FROM users
                    WHERE username = %s
                """, (username,))

                user = cursor.fetchone()

            if user is None:
                flash("Invalid username or password.", "error")
                return redirect(url_for("login"))

            if not user[5]:
                flash("Your account is inactive. Contact an administrator.", "error")
                return redirect(url_for("login"))

            if not check_password_hash(user[3], password):
                flash("Invalid username or password.", "error")
                return redirect(url_for("login"))

            session.clear()

            session["user_id"] = user[0]
            session["full_name"] = user[1]
            session["username"] = user[2]
            session["role"] = user[4]

            flash(f"Welcome, {user[1]}!", "success")

            return redirect(url_for("dashboard"))

        finally:
            connection.close()

    return render_template("login.html")

# =====================================
# LOGOUT ROUTE
# =====================================

@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            # Check whether an administrator already exists
            cursor.execute("""
                SELECT COUNT(*)
                FROM users
                WHERE role = 'Administrator'
            """)

            admin_count = cursor.fetchone()[0]

            if admin_count > 0:
                flash("Administrator account already exists.", "error")
                return redirect(url_for("login"))

            if request.method == "POST":

                full_name = request.form.get("full_name", "").strip()
                username = request.form.get("username", "").strip()
                password = request.form.get("password", "")
                confirm_password = request.form.get("confirm_password", "")

                if not full_name or not username or not password:
                    flash("Please complete all required fields.", "error")

                elif len(password) < 8:
                    flash("Password must contain at least 8 characters.", "error")

                elif password != confirm_password:
                    flash("Passwords do not match.", "error")

                else:
                    password_hash = generate_password_hash(password)

                    cursor.execute("""
                        INSERT INTO users
                            (full_name, username, password_hash, role)
                        VALUES
                            (%s, %s, %s, 'Administrator')
                    """, (full_name, username, password_hash))

                    connection.commit()

                    flash("Administrator account created successfully. Please log in.", "success")
                    return redirect(url_for("login"))

        return render_template("setup_admin.html")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


@app.route("/users")
@role_required("Administrator")
def users():

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT
                    user_id,
                    full_name,
                    username,
                    role,
                    is_active,
                    created_at
                FROM users
                ORDER BY created_at DESC
            """)

            user_list = cursor.fetchall()

        return render_template(
            "users.html",
            users=user_list
        )

    finally:
        connection.close()


@app.route("/users/add", methods=["GET", "POST"])
@role_required("Administrator")
def add_user():

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not full_name or not username or not password:
            flash("Please complete all required fields.", "error")
            return redirect(url_for("add_user"))

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
            return redirect(url_for("add_user"))

        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return redirect(url_for("add_user"))

        password_hash = generate_password_hash(password)

        connection = get_db_connection()

        try:
            with connection.cursor() as cursor:

                cursor.execute("""
                    INSERT INTO users
                        (full_name, username, password_hash, role)
                    VALUES
                        (%s, %s, %s, 'Staff')
                """, (full_name, username, password_hash))

            connection.commit()

            flash("Staff account created successfully.", "success")
            return redirect(url_for("users"))

        except UniqueViolation:
            connection.rollback()
            flash("This username is already taken. Please choose another.", "error")
            return redirect(url_for("add_user"))

        finally:
            connection.close()

    return render_template("add_user.html")


@app.route("/users/edit/<int:user_id>", methods=["GET", "POST"])
@role_required("Administrator")
def edit_user(user_id):

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT user_id, full_name, username, role
                FROM users
                WHERE user_id = %s
            """, (user_id,))

            user = cursor.fetchone()

            if user is None:
                flash("User account not found.", "error")
                return redirect(url_for("users"))

            if request.method == "POST":

                full_name = request.form.get("full_name", "").strip()
                username = request.form.get("username", "").strip()
                password = request.form.get("password", "")
                confirm_password = request.form.get("confirm_password", "")

                if not full_name or not username:
                    flash("Full name and username are required.", "error")
                    return redirect(url_for("edit_user", user_id=user_id))

                if password and len(password) < 8:
                    flash("Password must contain at least 8 characters.", "error")
                    return redirect(url_for("edit_user", user_id=user_id))

                if password != confirm_password:
                    flash("Passwords do not match.", "error")
                    return redirect(url_for("edit_user", user_id=user_id))

                if password:
                    password_hash = generate_password_hash(password)

                    cursor.execute("""
                        UPDATE users
                        SET full_name = %s,
                            username = %s,
                            password_hash = %s
                        WHERE user_id = %s
                    """, (full_name, username, password_hash, user_id))

                else:
                    cursor.execute("""
                        UPDATE users
                        SET full_name = %s,
                            username = %s
                        WHERE user_id = %s
                    """, (full_name, username, user_id))

                connection.commit()

                if user_id == session.get("user_id"):
                    session["full_name"] = full_name
                    session["username"] = username

                flash("User account updated successfully.", "success")
                return redirect(url_for("users"))

        return render_template("edit_user.html", user=user)

    except UniqueViolation:
        connection.rollback()
        flash("This username is already taken.", "error")
        return redirect(url_for("edit_user", user_id=user_id))

    finally:
        connection.close()


@app.route("/users/toggle-status/<int:user_id>", methods=["POST"])
@role_required("Administrator")
def toggle_user_status(user_id):

    if user_id == session.get("user_id"):
        flash("You cannot deactivate your own account.", "error")
        return redirect(url_for("users"))

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:

            cursor.execute("""
                SELECT role, is_active
                FROM users
                WHERE user_id = %s
                FOR UPDATE
            """, (user_id,))

            user = cursor.fetchone()

            if user is None:
                flash("User account not found.", "error")
                return redirect(url_for("users"))

            role = user[0]
            is_active = user[1]

            if role == "Administrator" and is_active:

                cursor.execute("""
                    SELECT COUNT(*)
                    FROM users
                    WHERE role = 'Administrator'
                    AND is_active = TRUE
                """)

                active_admin_count = cursor.fetchone()[0]

                if active_admin_count <= 1:
                    flash(
                        "The last active Administrator cannot be deactivated.",
                        "error"
                    )
                    return redirect(url_for("users"))

            new_status = not is_active

            cursor.execute("""
                UPDATE users
                SET is_active = %s
                WHERE user_id = %s
            """, (new_status, user_id))

            connection.commit()

            if new_status:
                flash("User account activated successfully.", "success")
            else:
                flash("User account deactivated successfully.", "success")

            return redirect(url_for("users"))

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "False") == "True")
