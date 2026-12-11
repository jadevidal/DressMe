from flask import Flask, render_template, request, redirect, url_for, jsonify, session
import mysql.connector
import os
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
import certifi
from uuid import uuid4
from PIL import Image

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]


UPLOAD_FOLDER = os.path.join(
    app.root_path, "static", "uploads"
)

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024


# Connect to TiDB Cloud
def get_db_connection():
    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST"),
        port=int(os.getenv("MYSQL_PORT")),
        user=os.getenv("MYSQL_USER"),
        password=os.getenv("MYSQL_PASSWORD"),
        database=os.getenv("MYSQL_DATABASE"),
        ssl_disabled=False,
        ssl_ca=certifi.where(),
        ssl_verify_cert=True
    )


# HOME PAGE
@app.route("/")
def home():
    return render_template("index.html")


# check username availability
@app.route("/check_username", methods=["GET"])
def check_username():
    username = request.args.get("username", "").strip()

    if not username:
        return jsonify({"exists": False})

    db = get_db_connection()
    cursor = db.cursor()

    sql = "SELECT user_id FROM users WHERE username = %s"
    cursor.execute(sql, (username,))
    existing_user = cursor.fetchone()

    cursor.close()
    db.close()

    return jsonify({"exists": bool(existing_user)})


# LOGIN
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]

        db = get_db_connection()
        cursor = db.cursor(dictionary=True)

        sql = """
        SELECT * FROM users
        WHERE username = %s
        """

        cursor.execute(sql, (username,))
        user = cursor.fetchone()

        cursor.close()
        db.close()

        if user and check_password_hash(user["password"], password):
            session.clear()
            session["user_id"] = user["user_id"]
            session["username"] = user["username"]

            return redirect(url_for("wardrobe"))
        else:
            return render_template(
                "login.html",
                error="Incorrect username or password. Please try again.",
                username=username
            )
        
    return render_template("login.html")


# REGISTER PAGE
@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        first_name = request.form["first_name"]
        last_name = request.form["last_name"]
        birthdate = request.form["birthdate"]
        username = request.form["username"]
        email = request.form["email"]
        password = request.form["password"]

        db = get_db_connection()
        cursor = db.cursor()

        cursor.execute(
            "SELECT user_id FROM users WHERE username = %s OR email = %s",
            (username, email)
        )

        existing_user = cursor.fetchone()

        if existing_user:
            cursor.close()
            db.close()
            return render_template(
                "register.html",
                error="Username or email already taken."
            )

        sql = """
        INSERT INTO users
        (first_name, last_name, birthdate, username, email, password)
        VALUES (%s, %s, %s, %s, %s, %s)
        """

        values = (
            first_name,
            last_name,
            birthdate,
            username,
            email,
            generate_password_hash(password)
        )

        cursor.execute(sql, values)
        db.commit()

        cursor.close()
        db.close()

        return redirect(url_for("login"))

    return render_template("register.html")


# WARDROBE PAGE
@app.route("/wardrobe")
def wardrobe():

    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    db = get_db_connection()
    cursor = db.cursor(dictionary=True)

    # Get user categories
    cursor.execute("""
        SELECT category_id, category_name
        FROM categories
        WHERE user_id = %s
        ORDER BY category_name
    """, (user_id,))

    categories = cursor.fetchall()

    # Get user clothing items
    cursor.execute("""
        SELECT clothing_items.*, categories.category_name
        FROM clothing_items
        JOIN categories
        ON clothing_items.category_id = categories.category_id
        AND clothing_items.user_id = categories.user_id
        WHERE clothing_items.user_id = %s
        ORDER BY clothing_items.item_id
    """, (user_id,))

    clothing_items = cursor.fetchall()

    cursor.close()
    db.close()

    return render_template(
        "wardrobe.html",
        categories=categories,
        clothing_items=clothing_items
    )


# CREATE CATEGORY
@app.route("/create_category", methods=["POST"])
def create_category():

    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]

    category_name = request.form.get(
        "category_name", ""
    ).strip()

    if not category_name:
        return jsonify({
            "error": "Enter a category name"
        }), 400

    if len(category_name) > 100:
        return jsonify({
            "error": "Category name is too long"
        }), 400

    db = None
    cursor = None

    try:

        db = get_db_connection()
        cursor = db.cursor()

        cursor.execute("""
            SELECT category_id
            FROM categories
            WHERE category_name = %s
            AND user_id = %s
        """, (category_name, user_id))

        if cursor.fetchone():
            return jsonify({
                "error": "Category already exists"
            }), 400

        cursor.execute("""
            INSERT INTO categories
            (category_name, user_id)
            VALUES (%s, %s)
        """, (category_name, user_id))

        category_id = cursor.lastrowid

        db.commit()

        return jsonify({
            "category_id": category_id,
            "category_name": category_name
        })

    except mysql.connector.Error as error:

        if db is not None:
            db.rollback()

        print("Category database error:", error)

        return jsonify({
            "error": "Unable to save category to database"
        }), 500

    finally:

        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()


# ADD CLOTHING ITEM
@app.route("/add_item", methods=["POST"])
def add_item():

    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    item_name = request.form.get("item_name")
    category_id = request.form.get("category_id")
    season = request.form.get("season")
    color = request.form.get("color")
    description = request.form.get("item_description", "").strip()
    if len(description) > 200:
        return "Description must be 200 characters or less.", 400

    image = request.files.get("image")

    clothing_types = [
        "Shirt", "Blouse", "Sweatshirt", "Sweater",
        "Jacket", "Tank Top", "Pants", "Shorts",
        "Skirt", "Shoes", "Necklace", "Bracelet", "Hat"
    ]

    if item_name not in clothing_types or not category_id:
        return "Please select a valid type and category.", 400

    if not image or not image.filename:
        return "Please upload an image.", 400

    db = get_db_connection()
    cursor = db.cursor()

    cursor.execute("""
        SELECT category_id
        FROM categories
        WHERE category_id = %s AND user_id = %s
    """, (category_id, user_id))

    if not cursor.fetchone():

        cursor.close()
        db.close()

        return "Invalid category.", 400

    filename = uuid4().hex + ".png"

    file_path = os.path.join(
        UPLOAD_FOLDER, filename
    )

    try:

        with Image.open(image.stream) as uploaded_image:

            if uploaded_image.format not in (
                "JPEG", "PNG", "WEBP"
            ):
                raise ValueError("Unsupported image format")

            uploaded_image.thumbnail((1600, 1600))

            uploaded_image.convert("RGBA").save(
                file_path, "PNG"
            )

    except Exception:

        if os.path.exists(file_path):
            os.remove(file_path)

        cursor.close()
        db.close()

        return "Please upload a valid image.", 400

    image_path = "uploads/" + filename

    try:

        cursor.execute("""
            INSERT INTO clothing_items
            (user_id, category_id, item_name, season,
             color, item_description, image_path)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            user_id,
            category_id,
            item_name,
            season,
            color,
            description,
            image_path
        ))

        db.commit()

    except mysql.connector.Error as error:

        db.rollback()

        if os.path.exists(file_path):
            os.remove(file_path)

        print("Clothing database error:", error)

        return "Unable to save clothing item.", 500

    finally:

        cursor.close()
        db.close()

    return redirect(url_for("wardrobe"))
# EDIT CLOTHING ITEMm
@app.route("/edit_item/<int:item_id>", methods=["POST"])
def edit_item(item_id):

    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]

    item_name = request.form.get("item_name")
    category_id = request.form.get("category_id")
    season = request.form.get("season")
    color = request.form.get("color")
    description = request.form.get("item_description", "")
    image = request.files.get("image")

    clothing_types = [
        "Shirt", "Blouse", "Sweatshirt", "Sweater",
        "Jacket", "Tank Top", "Pants", "Shorts",
        "Skirt", "Shoes", "Necklace", "Bracelet", "Hat"
    ]

    if item_name not in clothing_types or not category_id:
        return jsonify({"error": "Invalid type or category"}), 400

    db = None
    cursor = None
    new_file_path = None

    try:

        db = get_db_connection()
        cursor = db.cursor(dictionary=True)

        cursor.execute("""
            SELECT image_path
            FROM clothing_items
            WHERE item_id = %s AND user_id = %s
        """, (item_id, user_id))

        item = cursor.fetchone()

        if not item:
            return jsonify({"error": "Item not found"}), 404

        cursor.execute("""
            SELECT category_id, category_name
            FROM categories
            WHERE category_id = %s AND user_id = %s
        """, (category_id, user_id))

        category = cursor.fetchone()

        if not category:
            return jsonify({"error": "Invalid category"}), 400

        image_path = item["image_path"]

        if image and image.filename:

            filename = uuid4().hex + ".png"

            new_file_path = os.path.join(
                UPLOAD_FOLDER, filename
            )

            try:

                with Image.open(image.stream) as uploaded_image:

                    if uploaded_image.format not in (
                        "JPEG", "PNG", "WEBP"
                    ):
                        raise ValueError("Invalid image")

                    uploaded_image.thumbnail((1600, 1600))

                    uploaded_image.convert("RGBA").save(
                        new_file_path, "PNG"
                    )

            except Exception:

                if os.path.exists(new_file_path):
                    os.remove(new_file_path)

                return jsonify({
                    "error": "Please upload a valid image"
                }), 400

            image_path = "uploads/" + filename

        cursor.execute("""
            UPDATE clothing_items
            SET item_name = %s,
                category_id = %s,
                season = %s,
                color = %s,
                item_description = %s,
                image_path = %s
            WHERE item_id = %s AND user_id = %s
        """, (
            item_name,
            category_id,
            season,
            color,
            description,
            image_path,
            item_id,
            user_id
        ))

        db.commit()

        return jsonify({
            "success": True,
            "item_name": item_name,
            "category_id": category_id,
            "category_name": category["category_name"],
            "season": season,
            "color": color,
            "description": description,
            "image": url_for("static", filename=image_path)
        })

    except mysql.connector.Error as error:

        if db is not None:
            db.rollback()

        if new_file_path and os.path.exists(new_file_path):
            os.remove(new_file_path)

        print("Edit item error:", error)

        return jsonify({
            "error": "Unable to update clothing item"
        }), 500

    finally:

        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()
# LOGOUT
@app.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("home"))


# FAVORITES PAGE
@app.route("/favorites")
def favorites():

    if "user_id" not in session:
        return redirect(url_for("login"))

    return render_template('favorites.html')


if __name__ == "__main__":
    app.run(debug=True, port=5001,use_reloader=False)