# terminal launch command is python3 Checkpoint3/app.py

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Iterator, Sequence


ROOT = Path(__file__).resolve().parent.parent
SOURCE_DATABASE = ROOT / "Checkpoint2" / "Checkpoint2-dbase.sqlite3"
DEFAULT_DATABASE = Path(__file__).resolve().parent / "autoledger-demo.sqlite3"


# opens the demo database and adds its view and triggers if needed
def open_database(path: Path) -> sqlite3.Connection:
    """Open the demo database, making an isolated copy of the project seed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        if not SOURCE_DATABASE.exists():
            raise FileNotFoundError(f"Could not find the seed database: {SOURCE_DATABASE}")
        shutil.copy2(SOURCE_DATABASE, path)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(
        """CREATE VIEW IF NOT EXISTS AvailableFleet AS
           SELECT v.VehicleID, v.VehicleCategory, v.VehicleMake, v.VehicleModel,
                  v.DailyRate, l.LocationName, v.VehicleInsuranceExp,
                  v.VehicleNextServiceDate
           FROM Vehicle v JOIN Location l ON l.LocationID = v.VehicleLocationID
           WHERE v.VehicleStatus = 'READY'
             AND v.VehicleInsuranceExp >= date('now')
             AND v.VehicleNextServiceDate >= date('now')
             AND NOT EXISTS (
                 SELECT 1 FROM RentalVehicle rv JOIN Rental r ON r.RentalID = rv.RentalID
                 WHERE rv.VehicleID = v.VehicleID
                   AND r.RentalStatus IN ('ACTIVE', 'CONFIRMED')
                   AND r.RentalEnd > datetime('now')
             );
           CREATE TRIGGER IF NOT EXISTS trg_maintenance_open
           AFTER INSERT ON MaintenanceRecord FOR EACH ROW
           WHEN NEW.ServiceEnd IS NULL
           BEGIN
             UPDATE Vehicle SET VehicleStatus = 'MAINTENANCE'
             WHERE VehicleID = NEW.VehicleID AND VehicleStatus <> 'RETIRED';
             UPDATE Vehicle SET VehicleMeter = NEW.MeterAtService
             WHERE VehicleID = NEW.VehicleID AND VehicleMeter < NEW.MeterAtService;
           END;
           CREATE TRIGGER IF NOT EXISTS trg_maintenance_close
           AFTER UPDATE OF ServiceEnd ON MaintenanceRecord FOR EACH ROW
           WHEN OLD.ServiceEnd IS NULL AND NEW.ServiceEnd IS NOT NULL
           BEGIN
             UPDATE Vehicle SET VehicleStatus = 'READY', VehicleIssues = NULL,
                 VehicleFlags = NULL, VehicleNextServiceDate = date(NEW.ServiceEnd, '+90 days')
             WHERE VehicleID = NEW.VehicleID AND VehicleStatus = 'MAINTENANCE';
           END;"""
    )
    return connection


# groups related database changes so they save or roll back together
@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Commit all related writes together, or roll them all back on error."""
    try:
        yield
        connection.commit()
    except Exception:
        connection.rollback()
        raise

# empty spaces 
def read(prompt: str) -> str:
    return input(prompt).strip()


# keeps asking until the user enters a non-empty value
def required(prompt: str) -> str:
    while True:
        value = read(prompt)
        if value:
            return value
        print("Please enter a value.")


# reads and validates a whole number
def integer(prompt: str, minimum: int = 1) -> int:
    while True:
        value = read(prompt)
        try:
            number = int(value)
            if number >= minimum:
                return number
        except ValueError:
            pass
        print(f"Enter a whole number of at least {minimum}.")


# reads and validates a non negative money or meter value
def money(prompt: str, minimum: float = 0) -> float:
    while True:
        value = read(prompt)
        try:
            number = float(value)
            if number >= minimum:
                return number
        except ValueError:
            pass
        print(f"Enter an amount of at least {minimum:.2f}.")


# reads a date written in year month day format
def iso_date(prompt: str) -> date:
    while True:
        value = read(prompt)
        try:
            return date.fromisoformat(value)
        except ValueError:
            print("Use a valid date in YYYY-MM-DD format.")


# prints query results in aligned columns
def display(rows: Sequence[sqlite3.Row], empty: str = "No matching records.") -> None:
    if not rows:
        print(empty)
        return
    headers = list(rows[0].keys())
    values = [["" if row[h] is None else str(row[h]) for h in headers] for row in rows]
    widths = [max(len(headers[i]), *(len(row[i]) for row in values)) for i in range(len(headers))]
    print("  ".join(headers[i].ljust(widths[i]) for i in range(len(headers))))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in values:
        print("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))


# finds ready vehicles that match the selected category and price
def browse_fleet(connection: sqlite3.Connection) -> None:
    category = read("Category (CAR, TRUCK, MOTORCYCLE, AIRCRAFT, or blank for all): ").upper()
    maximum = read("Maximum daily rate (blank for any): ")
    if category and category not in {"CAR", "TRUCK", "MOTORCYCLE", "AIRCRAFT"}:
        print("Unknown category.")
        return
    try:
        max_rate = float(maximum) if maximum else None
        if max_rate is not None and max_rate < 0:
            raise ValueError
    except ValueError:
        print("Maximum rate must be a non-negative number.")
        return
    rows = connection.execute(
        """SELECT a.VehicleID, a.VehicleCategory AS Category,
                  a.VehicleMake || ' ' || a.VehicleModel AS Vehicle,
                  a.DailyRate, v.MeterUnit, a.LocationName AS Branch
           FROM AvailableFleet a JOIN Vehicle v ON v.VehicleID = a.VehicleID
           WHERE (? = '' OR a.VehicleCategory = ?)
             AND (? IS NULL OR a.DailyRate <= ?)
           ORDER BY a.VehicleCategory, a.DailyRate""",
        (category, category, max_rate, max_rate),
    ).fetchall()
    display(rows)


# searches customer rental records and their pickup and return branches
def customer_history(connection: sqlite3.Connection) -> None:
    term = required("Customer first or last name (partial match): ")
    rows = connection.execute(
        """SELECT c.CustomerID, c.CustomerFName || ' ' || c.CustomerLName AS Customer,
                  r.RentalID, r.RentalStatus, r.RentalStart, r.RentalEnd,
                  pl.LocationName AS Pickup, rl.LocationName AS Return
           FROM Customer c LEFT JOIN Rental r ON r.CustomerID = c.CustomerID
           LEFT JOIN Location pl ON pl.LocationID = r.RentalPickupLocationID
           LEFT JOIN Location rl ON rl.LocationID = r.RentalReturnLocationID
           WHERE c.CustomerFName LIKE ? OR c.CustomerLName LIKE ?
           ORDER BY c.CustomerLName, r.RentalStart DESC""",
        (f"%{term}%", f"%{term}%"),
    ).fetchall()
    display(rows)


# summarizes vehicle counts, rates, and maintenance spending
def fleet_summary(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        """SELECT l.LocationName AS Branch, v.VehicleStatus AS Status,
                  COUNT(*) AS Vehicles, ROUND(AVG(v.DailyRate), 2) AS AverageDailyRate
           FROM Vehicle v JOIN Location l ON l.LocationID = v.VehicleLocationID
           GROUP BY l.LocationID, v.VehicleStatus
           ORDER BY l.LocationName, v.VehicleStatus"""
    ).fetchall()
    display(rows)
    total = connection.execute(
        "SELECT ROUND(SUM(ServiceCost), 2) AS TotalMaintenanceSpend FROM MaintenanceRecord"
    ).fetchall()
    print("\nFleet maintenance summary")
    display(total)


# adds a new customer to the database
def register_customer(connection: sqlite3.Connection) -> None:
    first = required("First name: ")
    last = required("Last name: ")
    dob = iso_date("Date of birth (YYYY-MM-DD): ")
    email = required("Email: ")
    phone = required("Phone: ")
    with transaction(connection):
        cursor = connection.execute(
            """INSERT INTO Customer
               (CustomerFName, CustomerLName, CustomerDoB, CustomerEmail, CustomerPhone)
               VALUES (?, ?, ?, ?, ?)""",
            (first, last, dob.isoformat(), email, phone),
        )
    print(f"Customer registered with ID {cursor.lastrowid}.")


# checks customer and vehicle eligibility before saving a reservation
def create_reservation(connection: sqlite3.Connection) -> None:
    customer_id = integer("Customer ID: ")
    vehicle_id = integer("Vehicle ID: ")
    start = iso_date("Pickup date (YYYY-MM-DD): ")
    end = iso_date("Return date (YYYY-MM-DD): ")
    if start < date.today():
        print("Pickup date must be today or later.")
        return
    if end <= start:
        print("Return date must be after pickup date.")
        return
    customer = connection.execute(
        "SELECT CustomerID FROM Customer WHERE CustomerID = ?", (customer_id,)
    ).fetchone()
    vehicle = connection.execute(
        """SELECT v.*, l.LocationID AS BranchID FROM Vehicle v
           JOIN Location l ON l.LocationID = v.VehicleLocationID
           WHERE v.VehicleID = ?""", (vehicle_id,)
    ).fetchone()
    if not customer:
        print("Customer not found.")
        return
    if not vehicle:
        print("Vehicle not found.")
        return
    if vehicle["VehicleStatus"] != "READY":
        print("That vehicle is not marked ready.")
        return
    if date.fromisoformat(vehicle["VehicleInsuranceExp"]) < end:
        print("That vehicle's insurance expires before the return date.")
        return
    if date.fromisoformat(vehicle["VehicleNextServiceDate"]) < start:
        print("That vehicle is due for service before pickup.")
        return
    overlap = connection.execute(
        """SELECT 1 FROM RentalVehicle rv JOIN Rental r ON r.RentalID = rv.RentalID
           WHERE rv.VehicleID = ? AND r.RentalStatus IN ('ACTIVE', 'CONFIRMED')
             AND r.RentalStart < ? AND r.RentalEnd > ? LIMIT 1""",
        (vehicle_id, end.isoformat(), start.isoformat()),
    ).fetchone()
    if overlap:
        print("That vehicle already has a rental during those dates.")
        return
    requirements = connection.execute(
        """SELECT lr.RatingCode FROM VehicleRequiredRating vr
           JOIN LicenseRating lr ON lr.RatingID = vr.RatingID
           WHERE vr.VehicleID = ?""", (vehicle_id,)
    ).fetchall()
    if requirements:
        ratings = connection.execute(
            """SELECT DISTINCT lr.RatingCode FROM CustomerLicense cl
               JOIN LicenseQualification lq ON lq.LicenseID = cl.LicenseID
               JOIN LicenseRating lr ON lr.RatingID = lq.RatingID
               WHERE cl.CustomerID = ? AND cl.LicenseStatus = 'VALID'
                 AND cl.LicenseExpireDate >= ? AND lq.QualificationExpireDate >= ?""",
            (customer_id, start.isoformat(), start.isoformat()),
        ).fetchall()
        held = {row["RatingCode"] for row in ratings}
        missing = [row["RatingCode"] for row in requirements if row["RatingCode"] not in held]
        if missing:
            print("Customer is missing required rating(s): " + ", ".join(missing))
            return
    days = (end - start).days
    total = vehicle["DailyRate"] * days
    pickup_time = f"{start.isoformat()} 09:00"
    return_time = f"{end.isoformat()} 09:00"
    with transaction(connection):
        cursor = connection.execute(
            """INSERT INTO Rental
               (CustomerID, RentalPickupLocationID, RentalReturnLocationID,
                RentalStart, RentalEnd, RentalStatus)
               VALUES (?, ?, ?, ?, ?, 'CONFIRMED')""",
            (customer_id, vehicle["BranchID"], vehicle["BranchID"], pickup_time, return_time),
        )
        connection.execute(
            """INSERT INTO RentalVehicle
               (RentalID, VehicleID, QuotedDailyRate, QuotedDays)
               VALUES (?, ?, ?, ?)""",
            (cursor.lastrowid, vehicle_id, vehicle["DailyRate"], days),
        )
    print(f"Reservation {cursor.lastrowid} confirmed for {days} day(s), ${total:.2f} total.")


# changes a rental to a selected status
def update_rental_status(connection: sqlite3.Connection) -> None:
    rental_id = integer("Rental ID: ")
    row = connection.execute(
        "SELECT RentalStatus FROM Rental WHERE RentalID = ?", (rental_id,)
    ).fetchone()
    if not row:
        print("Rental not found.")
        return
    print(f"Current status: {row['RentalStatus']}")
    status = required("New status (CONFIRMED, ACTIVE, COMPLETED, CANCELLED): ").upper()
    if status not in {"CONFIRMED", "ACTIVE", "COMPLETED", "CANCELLED"}:
        print("Unknown rental status.")
        return
    with transaction(connection):
        connection.execute(
            "UPDATE Rental SET RentalStatus = ? WHERE RentalID = ?", (status, rental_id)
        )
    print(f"Rental {rental_id} updated to {status}.")


# removes a confirmed rental and its linked vehicle rows
def cancel_reservation(connection: sqlite3.Connection) -> None:
    rental_id = integer("Confirmed rental ID to cancel: ")
    row = connection.execute(
        "SELECT RentalStatus FROM Rental WHERE RentalID = ?", (rental_id,)
    ).fetchone()
    if not row:
        print("Rental not found.")
        return
    if row["RentalStatus"] != "CONFIRMED":
        print("Only confirmed reservations can be removed from this menu.")
        return
    with transaction(connection):
        connection.execute("DELETE FROM RentalVehicle WHERE RentalID = ?", (rental_id,))
        connection.execute("DELETE FROM Rental WHERE RentalID = ?", (rental_id,))
    print(f"Confirmed reservation {rental_id} cancelled and removed.")


# records a new service visit and lets the trigger mark the vehicle unavailable
def open_maintenance(connection: sqlite3.Connection) -> None:
    vehicle_id = integer("Vehicle ID: ")
    vehicle = connection.execute(
        "SELECT VehicleStatus, VehicleMeter FROM Vehicle WHERE VehicleID = ?", (vehicle_id,)
    ).fetchone()
    if not vehicle:
        print("Vehicle not found.")
        return
    if vehicle["VehicleStatus"] == "RETIRED":
        print("Retired vehicles cannot be sent for service.")
        return
    description = required("Service description: ")
    cost = money("Estimated service cost: $")
    meter = money(f"Meter reading ({vehicle['VehicleMeter']} current): ")
    if meter < vehicle["VehicleMeter"]:
        print("Meter reading cannot be lower than the current vehicle meter.")
        return
    with transaction(connection):
        cursor = connection.execute(
            """INSERT INTO MaintenanceRecord
               (VehicleID, ServiceStart, ServiceEnd, ServiceDescription, ServiceCost, MeterAtService)
               VALUES (?, ?, NULL, ?, ?, ?)""",
            (vehicle_id, datetime.now().strftime("%Y-%m-%d %H:%M"), description, cost, meter),
        )
    print(f"Maintenance record {cursor.lastrowid} opened; the database trigger marks the vehicle in service.")


MENU = [
    ("Browse available fleet", browse_fleet),
    ("Search customer rental history", customer_history),
    ("View branch fleet and maintenance summary", fleet_summary),
    ("Register a customer", register_customer),
    ("Create a rental reservation", create_reservation),
    ("Update rental status", update_rental_status),
    ("Cancel a confirmed reservation", cancel_reservation),
    ("Open a maintenance record", open_maintenance),
]


# starts the menu and keeps the database connection open until exit
def main() -> None:
    parser = argparse.ArgumentParser(description="AutoLedger rental fleet command-line demo")
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE,
                        help=f"SQLite database path (default: {DEFAULT_DATABASE})")
    args = parser.parse_args()
    connection = open_database(args.db)
    try:
        while True:
            print("AutoLedger | Rental Vehicle Management")
            print(f"Database: {args.db}\n")
            print("\nMain menu")
            for index, (label, _) in enumerate(MENU, start=1):
                print(f"  {index}. {label}")
            print("  0. Exit")
            choice = read("Select an operation: ")
            if choice == "0":
                break
            if not choice.isdigit() or not 1 <= int(choice) <= len(MENU):
                print("Choose one of the listed menu numbers.")
                input("Press enter to continue.")
                clear_terminal()
                continue
            try:
                MENU[int(choice) - 1][1](connection)
            except sqlite3.IntegrityError as error:
                connection.rollback()
                print(f"The database rejected that change: {error}")
            except sqlite3.Error as error:
                connection.rollback()
                print(f"Database operation failed: {error}")
            input("\nPress enter to return to the menu.")
            clear_terminal()
    except (EOFError, KeyboardInterrupt):
        print("\nExiting AutoLedger.")
    finally:
        connection.close()


def clear_terminal() -> None:
    os.system("cls" if os.name == "nt" else "clear")


if __name__ == "__main__":
    main()
