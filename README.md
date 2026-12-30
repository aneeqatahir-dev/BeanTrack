# BeanTrack – Coffee Shop Management System

## Project Overview

BeanTrack is a web-based Coffee Shop Management System developed to simplify and organize the daily operations of a coffee shop.

The system provides a centralized platform for managing inventory, coffee products, recipes, suppliers, purchases, sales, and business performance. It also includes role-based access for Administrators and Staff members.

## Key Features

### 1. Dashboard
- Overview of important business information.
- Inventory alerts and key performance indicators.
- Sales and revenue summaries.

### 2. Ingredient Management
- Add and manage ingredients.
- Monitor available stock.
- Set minimum and maximum stock limits.
- Activate and deactivate ingredients.

### 3. Product Management
- Manage coffee products and their selling prices.
- Organize the coffee menu.
- Display product images.

### 4. Recipe Management
- Configure recipes for coffee products.
- Define ingredient quantities required for each product.
- Track recipe configuration status.

### 5. Supplier Management
- Maintain supplier information.
- Manage supplier records.

### 6. Purchase Management
- Record ingredient purchases.
- Track purchase details.
- Update inventory when purchases are received.

### 7. Inventory Management
- Monitor ingredient stock levels.
- Record inventory transactions.
- Track stock adjustments and wastage.
- Identify low-stock ingredients.

### 8. Point of Sale (POS)
- Process customer orders.
- Select products and quantities.
- Calculate order totals.

### 9. Sales Management
- View sales records and order details.
- Manage order status and cancellations.
- Handle refund records and delivery status.

### 10. Analytics and Predictions
- Review business performance.
- Analyze sales and revenue information.
- View inventory and business insights.

### 11. User and Role Management
- Secure user authentication.
- Administrator and Staff roles.
- Manage user accounts and access permissions.

## Technologies Used

| Technology | Purpose |
|---|---|
| Python | Backend programming |
| Flask | Web application framework |
| PostgreSQL | Relational database |
| Psycopg | PostgreSQL connectivity |
| HTML | Web page structure |
| CSS | Styling and layout |
| JavaScript | Frontend interactivity |
| Bootstrap / CSS styling | Interface presentation, where applicable |

## Project Structure

```text
BEANTRACK/
│
├── app.py
├── config.py
├── database.py
├── create_admin.py
├── requirements.txt
├── .gitignore
│
├── static/
│   ├── css/
│   │   └── style.css
│   ├── js/
│   │   └── main.js
│   └── images/
│
└── templates/
    ├── dashboard.html
    ├── login.html
    ├── ingredients.html
    ├── products.html
    ├── recipes.html
    ├── suppliers.html
    ├── purchases.html
    ├── inventory.html
    ├── pos.html
    ├── sales.html
    ├── analytics.html
    └── ...
```

## Installation and Setup

### Prerequisites
- Python 3.12 or compatible version
- PostgreSQL
- Visual Studio Code (recommended)

### 1. Clone the Repository

```bash
git clone https://github.com/aneeqatahir-dev/BeanTrack.git
cd BeanTrack
```

### 2. Create a Virtual Environment

```bash
python -m venv .venv
```

Activate it on Windows:

```bash
.venv\Scripts\activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure PostgreSQL

Create a PostgreSQL database named:

```text
beantrack_db
```

Configure the database connection and Flask secret key through a local `.env` file using these variable names:

```env
SECRET_KEY=your_secret_key
DB_HOST=localhost
DB_PORT=5432
DB_NAME=beantrack_db
DB_USER=your_database_username
DB_PASSWORD=your_database_password
```

Ensure the required project database tables are initialized before running the application.

### 5. Run the Application

```bash
python app.py
```

Open the application in your browser at:

```text
http://127.0.0.1:5000
```

## Project Purpose

BeanTrack was developed as an academic database and web development project to demonstrate the practical application of database management, CRUD operations, inventory control, sales processing, authentication, and reporting in a coffee shop environment.

## Repository

[BeanTrack – GitHub Repository](https://github.com/aneeqatahir-dev/BeanTrack)