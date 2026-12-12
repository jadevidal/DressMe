import re
from datetime import date
from flask import Flask, render_template, request, redirect, url_for, jsonify, session
import mysql.connector
import os
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
import certifi
from uuid import uuid4
from PIL import Image
from werkzeug.exceptions import RequestEntityTooLarge
import cloudinary
import cloudinary.uploader
from io import BytesIO

load_dotenv()

cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
    secure=True
)

print("Cloud name loaded:", bool(cloudinary.config().cloud_name))
print("API key loaded:", bool(cloudinary.config().api_key))
print("API secret loaded:", bool(cloudinary.config().api_secret))

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]


UPLOAD_FOLDER = os.path.join(
    app.root_path, "static", "uploads"
)

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

MAX_IMAGE_SIZE = 5 * 1024 * 1024

app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024


@app.errorhandler(RequestEntityTooLarge)
def handle_large_upload(error):
    return jsonify({
        "error": "Your image is too large. Please upload an image smaller than 5 MB."
    }), 413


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

# Upload image to Cloudinary 
def upload_to_cloudinary(processed_image):
    buffer = BytesIO()

    processed_image.save(buffer, format="PNG")

    buffer.seek(0)

    result = cloudinary.uploader.upload(
        buffer,
        folder="dressme",
        public_id=uuid4().hex,
        resource_type="image",
        overwrite=False
    )

    return result["secure_url"]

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

        first_name = request.form.get("first_name", "").strip()
        last_name = request.form.get("last_name", "").strip()
        birthdate = request.form.get("birthdate", "")
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        # Check that all fields are filled
        if not all([first_name, last_name, birthdate,
                    username, email, password]):
            return render_template(
                "register.html",
                error="Please fill out all fields."
            )

        # Validate first name
        if not first_name.replace(" ", "").replace("-", "").replace("'", "").isalpha():
            return render_template(
                "register.html",
                error="Please enter a valid first name without numbers."
            )

        # Validate last name
        if not last_name.replace(" ", "").replace("-", "").replace("'", "").isalpha():
            return render_template(
                "register.html",
                error="Please enter a valid last name without numbers."
            )

        # Validate email
        email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"

        if not re.fullmatch(email_pattern, email):
            return render_template(
                "register.html",
                error="Please enter a valid email address."
            )

        # Validate birthday and age
        try:
            birthday = date.fromisoformat(birthdate)
            today = date.today()

            if birthday > today:
                return render_template(
                    "register.html",
                    error="Birthdate cannot be in the future."
                )

            age = today.year - birthday.year - (
                (today.month, today.day) <
                (birthday.month, birthday.day)
            )

            if age < 13:
                return render_template(
                    "register.html",
                    error="You must be at least 13 years old to register."
                )

        except ValueError:
            return render_template(
                "register.html",
                error="Please enter a valid birthdate."
            )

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
        return jsonify({
            "error": "Your session has expired. Please log in again."
        }), 401

    user_id = session["user_id"]

    item_name = request.form.get("item_name")
    category_id = request.form.get("category_id")
    season = request.form.get("season")
    color = request.form.get("color")
    description = request.form.get("item_description", "").strip()
    image = request.files.get("image")

    clothing_types = [
        "Shirt", "Blouse", "Sweatshirt", "Sweater",
        "Jacket", "Tank Top", "Pants", "Shorts",
        "Skirt", "Shoes", "Necklace", "Bracelet", "Hat"
    ]

    if item_name not in clothing_types:
        return jsonify({
            "error": "Please select a valid clothing type."
        }), 400

    if not category_id:
        return jsonify({
            "error": "Please select or create a category."
        }), 400

    if len(description) > 200:
        return jsonify({
            "error": "Your description must be 200 characters or less."
        }), 400

    if not image or not image.filename:
        return jsonify({
            "error": "Please select an image to upload."
        }), 400

    # Check image size
    image.stream.seek(0, os.SEEK_END)
    image_size = image.stream.tell()
    image.stream.seek(0)

    if image_size > MAX_IMAGE_SIZE:
        return jsonify({
            "error": "Your image exceeds the 5 MB limit. Please choose a smaller image."
        }), 413

    if image_size == 0:
        return jsonify({
            "error": "The selected image is empty. Please choose another image."
        }), 400

    db = None
    cursor = None
    file_path = None
    saved = False

    try:

        db = get_db_connection()
        cursor = db.cursor()

        # Check category ownership
        cursor.execute("""
            select category_id
            from categories
            where category_id = %s and user_id = %s
        """, (category_id, user_id))

        if not cursor.fetchone():
            return jsonify({
                "error": "This category is no longer available. Please select another category."
            }), 400

        filename = uuid4().hex + ".png"

        file_path = os.path.join(
            UPLOAD_FOLDER, filename
        )

        # Validate and process image
        try:

            with Image.open(image.stream) as uploaded_image:

                if uploaded_image.format not in (
                    "JPEG", "PNG", "WEBP"
                ):
                    return jsonify({
                        "error": "Unsupported image format. Please upload a PNG, JPG, JPEG, or WebP image."
                    }), 400

                uploaded_image.thumbnail((1600, 1600))

                processed_image = uploaded_image.convert("RGBA")

        except Exception as error:

            print("Image processing error:", error)

            return jsonify({
                "error": "This image could not be opened. It may be corrupted or unsupported. Please choose another image."
            }), 400

        # Upload image to Cloudinary
        try:

            image_path = upload_to_cloudinary(processed_image)

        except Exception as error:

            print("Cloudinary upload error:", error)

            return jsonify({
                "error": "Unable to upload your image. Please try again."
            }), 500

        # Save clothing item
        cursor.execute("""
            insert into clothing_items
            (user_id, category_id, item_name, season,
             color, item_description, image_path)
            values (%s, %s, %s, %s, %s, %s, %s)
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
        saved = True

        return jsonify({
            "success": True
        })

    except mysql.connector.Error as error:

        if db is not None:
            db.rollback()

        print("Clothing database error:", error)

        return jsonify({
            "error": "Unable to save your clothing item to the database. Please try again."
        }), 500

    finally:

        if not saved and file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError as error:
                print("Image cleanup error:", error)

        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()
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

            try:

                with Image.open(image.stream) as uploaded_image:

                    if uploaded_image.format not in (
                        "JPEG", "PNG", "WEBP"
                    ):
                        raise ValueError("Invalid image")

                    uploaded_image.thumbnail((1600, 1600))

                    processed_image = uploaded_image.convert("RGBA")

            except Exception:

                return jsonify({
                    "error": "Please upload a valid image"
                }), 400

            try:

                image_path = upload_to_cloudinary(processed_image)

            except Exception as error:

                print("Cloudinary upload error:", error)

                return jsonify({
                    "error": "Unable to upload replacement image"
                }), 500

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
            "image": image_path if image_path.startswith("https://")
                else url_for("static", filename=image_path)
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
@app.route("/save_outfit", methods=["POST"])
def save_outfit():

    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]
    data = request.get_json(silent=True) or {}

    outfit_name = data.get("outfit_name", "")
    description = data.get("outfit_description", "")
    category_id = data.get("category_id")
    season = data.get("season")
    item_ids = data.get("item_ids", [])

    if not isinstance(outfit_name, str):
        return jsonify({"error": "Invalid outfit name"}), 400

    outfit_name = outfit_name.strip()

    if not outfit_name:
        return jsonify({"error": "Please enter an outfit name"}), 400

    if len(outfit_name) > 100:
        return jsonify({"error": "Outfit name is too long"}), 400

    if not isinstance(description, str):
        return jsonify({"error": "Invalid description"}), 400

    description = description.strip()

    if len(description) > 255:
        return jsonify({"error": "Description is too long"}), 400

    if not isinstance(item_ids, list) or not item_ids:
        return jsonify({"error": "Please select clothing items"}), 400

    if not category_id or not season:
        return jsonify({"error": "Please select a category and season"}), 400

    if season not in ["Spring", "Summer", "Fall", "Winter", "All Seasons"]:
        return jsonify({"error": "Invalid season"}), 400

    try:
        category_id = int(category_id)
        item_ids = list(dict.fromkeys(int(item_id) for item_id in item_ids))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid selection"}), 400

    db = None
    cursor = None

    try:

        db = get_db_connection()
        cursor = db.cursor()

        cursor.execute("""
            select category_id
            from categories
            where category_id = %s and user_id = %s
        """, (category_id, user_id))

        if not cursor.fetchone():
            return jsonify({"error": "Invalid category"}), 400

        for item_id in item_ids:

            cursor.execute("""
                select item_id
                from clothing_items
                where item_id = %s and user_id = %s
            """, (item_id, user_id))

            if not cursor.fetchone():
                return jsonify({"error": "Invalid clothing item"}), 400

        cursor.execute("""
                    insert into outfits
                    (outfit_name, outfit_description, user_id, category_id, season)
                    values (%s, %s, %s, %s, %s)
                """, (outfit_name, description, user_id, category_id, season))

        outfit_id = cursor.lastrowid

        for item_id in item_ids:

            cursor.execute("""
                insert into outfit_items
                (outfit_id, item_id)
                values (%s, %s)
            """, (outfit_id, item_id))

        cursor.execute("""
            insert into favorites
            (user_id, outfit_id)
            values (%s, %s)
        """, (user_id, outfit_id))

        db.commit()

        return jsonify({
            "success": True,
            "outfit_id": outfit_id
        })

    except mysql.connector.Error as error:

        if db is not None:
            db.rollback()

        print(error)

        return jsonify({
            "error": "Unable to save outfit"
        }), 500

    finally:

        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()
@app.route("/edit_category/<int:category_id>", methods=["POST"])
def edit_category(category_id):
    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]
    category_name = request.form.get("category_name", "").strip()

    if not category_name or len(category_name) > 50:
        return jsonify({"error": "Enter a valid category name"}), 400

    db = None
    cursor = None

    try:
        db = get_db_connection()
        cursor = db.cursor()

        cursor.execute("""
            select category_id
            from categories
            where category_id = %s and user_id = %s
        """, (category_id, user_id))

        if not cursor.fetchone():
            return jsonify({"error": "Category not found"}), 404

        cursor.execute("""
            select category_id
            from categories
            where category_name = %s
            and user_id = %s
            and category_id != %s
        """, (category_name, user_id, category_id))

        if cursor.fetchone():
            return jsonify({"error": "Category already exists"}), 400

        cursor.execute("""
            update categories
            set category_name = %s
            where category_id = %s and user_id = %s
        """, (category_name, category_id, user_id))

        db.commit()

        return jsonify({
            "success": True,
            "category_id": category_id,
            "category_name": category_name
        })

    except mysql.connector.Error as error:
        if db is not None:
            db.rollback()

        print(error)
        return jsonify({"error": "Unable to edit category"}), 500

    finally:
        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()


@app.route("/delete_category/<int:category_id>", methods=["POST"])
def delete_category(category_id):
    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]
    db = None
    cursor = None

    try:
        db = get_db_connection()
        cursor = db.cursor()

        cursor.execute("""
            select category_id
            from categories
            where category_id = %s and user_id = %s
            for update
        """, (category_id, user_id))

        if not cursor.fetchone():
            return jsonify({"error": "Category not found"}), 404

        cursor.execute("""
            select item_id
            from clothing_items
            where category_id = %s and user_id = %s
            limit 1
        """, (category_id, user_id))

        if cursor.fetchone():
            return jsonify({
                "error": "Move clothing items to another category first"
            }), 400

        cursor.execute("""
            select outfit_id
            from outfits
            where category_id = %s and user_id = %s
            limit 1
        """, (category_id, user_id))

        if cursor.fetchone():
            return jsonify({
                "error": "This category is being used by a saved outfit"
            }), 400

        cursor.execute("""
            delete from categories
            where category_id = %s and user_id = %s
        """, (category_id, user_id))

        db.commit()

        return jsonify({"success": True})

    except mysql.connector.Error as error:
        if db is not None:
            db.rollback()

        print(error)
        return jsonify({"error": "Unable to delete category"}), 500

    finally:
        if cursor is not None:
            cursor.close()

        if db is not None:
            db.close()
# DELETE CLOTHING ITEM
@app.route("/delete_item/<int:item_id>", methods=["POST"])
def delete_item(item_id):

    if "user_id" not in session:
        return jsonify({"error": "Not logged in"}), 401

    user_id = session["user_id"]

    db = None
    cursor = None

    try:

        db = get_db_connection()
        cursor = db.cursor(dictionary=True)

        # Check that the clothing item belongs to the user
        cursor.execute("""
            select item_id, image_path
            from clothing_items
            where item_id = %s and user_id = %s
            for update
        """, (item_id, user_id))

        item = cursor.fetchone()

        if not item:
            return jsonify({
                "error": "Clothing item not found"
            }), 404

        # Check if the item belongs to an active favorite
        cursor.execute("""
            select oi.outfit_id
            from outfit_items oi
            join favorites f
                on oi.outfit_id = f.outfit_id
            where oi.item_id = %s
            limit 1
        """, (item_id,))

        if cursor.fetchone():
            return jsonify({
                "error": "This clothing item is part of a favorite outfit. Remove the outfit from Favorites before deleting this item."
            }), 409

        # Remove old outfit relationships for this user
        cursor.execute("""
            delete oi
            from outfit_items oi
            join outfits o
                on oi.outfit_id = o.outfit_id
            left join favorites f
                on oi.outfit_id = f.outfit_id
            where oi.item_id = %s
            and o.user_id = %s
            and f.outfit_id is null
        """, (item_id, user_id))

        # Check for any remaining outfit relationships
        cursor.execute("""
            select outfit_id
            from outfit_items
            where item_id = %s
            limit 1
        """, (item_id,))

        if cursor.fetchone():
            db.rollback()

            return jsonify({
                "error": "This clothing item is still connected to another saved outfit."
            }), 409

        # Delete clothing item from database
        cursor.execute("""
            delete from clothing_items
            where item_id = %s and user_id = %s
        """, (item_id, user_id))

        db.commit()

        return jsonify({"success": True})

    except mysql.connector.Error as error:

        if db is not None:
            db.rollback()

        print("Delete clothing item error:", error)

        return jsonify({
            "error": "Unable to delete clothing item"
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

    user_id = session["user_id"]

    db = get_db_connection()
    cursor = db.cursor(dictionary=True)

    try:

        cursor.execute("""
            select favorites.favorite_id,
                   outfits.outfit_id,
                   outfits.outfit_name,
                   outfits.outfit_description,
                   outfits.season,
                   categories.category_name
            from favorites
            join outfits
                on favorites.outfit_id = outfits.outfit_id
                and favorites.user_id = outfits.user_id
            join categories
                on outfits.category_id = categories.category_id
                and outfits.user_id = categories.user_id
            where favorites.user_id = %s
            order by favorites.favorite_id desc
        """, (user_id,))

        favorite_outfits = cursor.fetchall()

        for outfit in favorite_outfits:

            cursor.execute("""
                select clothing_items.item_id,
                       clothing_items.item_name,
                       clothing_items.image_path
                from outfit_items
                join clothing_items
                    on outfit_items.item_id = clothing_items.item_id
                where outfit_items.outfit_id = %s
                and clothing_items.user_id = %s
                order by clothing_items.item_id
            """, (outfit["outfit_id"], user_id))

            outfit["items"] = cursor.fetchall()

        return render_template(
            "favorites.html",
            favorite_outfits=favorite_outfits
        )

    finally:

        cursor.close()
        db.close()


# REMOVE FAVORITE
@app.route("/remove_favorite/<int:favorite_id>", methods=["POST"])
def remove_favorite(favorite_id):

    if "user_id" not in session:
        return redirect(url_for("login"))

    user_id = session["user_id"]

    db = get_db_connection()
    cursor = db.cursor()

    try:

        # Find the outfit belonging to this user
        cursor.execute("""
            select o.outfit_id
            from favorites f
            join outfits o on f.outfit_id = o.outfit_id
            where f.favorite_id = %s
            and f.user_id = %s
            and o.user_id = %s
            for update
        """, (favorite_id, user_id, user_id))

        outfit = cursor.fetchone()

        if not outfit:
            return "Favorite not found.", 404

        outfit_id = outfit[0]

        # Remove the favorite
        cursor.execute("""
            delete from favorites
            where favorite_id = %s
            and user_id = %s
        """, (favorite_id, user_id))

        # Check if another favorite references the outfit
        cursor.execute("""
            select favorite_id
            from favorites
            where outfit_id = %s
            limit 1
        """, (outfit_id,))

        if not cursor.fetchone():

            # Remove clothing relationships
            cursor.execute("""
                delete from outfit_items
                where outfit_id = %s
            """, (outfit_id,))

            # Remove the saved outfit
            cursor.execute("""
                delete from outfits
                where outfit_id = %s
                and user_id = %s
            """, (outfit_id, user_id))

        db.commit()

    except mysql.connector.Error as error:

        db.rollback()
        print("Remove favorite error:", error)
        return "Unable to remove favorite.", 500

    finally:

        cursor.close()
        db.close()

    return redirect(url_for("favorites"))
if __name__ == "__main__":
    app.run(debug=True, port=5001,use_reloader=False)