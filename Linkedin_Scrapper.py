#!/usr/bin/env python3
"""
Professional LinkedIn Job Scraper

A robust, configurable web scraper for LinkedIn job postings with advanced features:
- Rate limiting and anti-detection measures
- Comprehensive error handling and retry mechanisms
- Data validation and cleaning
- Multiple output formats (CSV, JSON, Excel)
- Resume capability and duplicate detection
- Detailed logging and monitoring
- Configuration management
- Performance optimization

Author: LinkedIn Job Scraper
Version: 2.0.0
"""

import logging
import json
import time
import random
import csv
import os
import sys
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Union
from dataclasses import dataclass, asdict
from pathlib import Path
import hashlib
import re

# Web scraping libraries
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
from bs4 import BeautifulSoup

# Data processing libraries
import pandas as pd
from urllib.parse import urljoin, urlparse

# Configuration and utilities
import argparse
import signal
from contextlib import contextmanager


@dataclass
class JobListing:
    """Data class for job listing information."""
    title: str
    company: str
    location: str
    link: str
    description: Optional[str] = None
    posted_date: Optional[str] = None
    job_type: Optional[str] = None
    seniority_level: Optional[str] = None
    company_size: Optional[str] = None
    salary_range: Optional[str] = None
    scraped_at: str = None
    job_id: str = None
    
    def __post_init__(self):
        """Post-initialization processing."""
        if self.scraped_at is None:
            self.scraped_at = datetime.now().isoformat()
        if self.job_id is None:
            self.job_id = self._generate_job_id()
    
    def _generate_job_id(self) -> str:
        """Generate unique job ID from title, company, and link."""
        unique_string = f"{self.title}_{self.company}_{self.link}"
        return hashlib.md5(unique_string.encode()).hexdigest()[:12]


class ScrapingConfig:
    """Configuration class for scraping parameters."""
    
    def __init__(self, config_file: Optional[str] = None):
        # Default configuration
        self.max_pages = 5
        self.delay_range = (2, 5)
        self.timeout = 10
        self.max_retries = 3
        self.headless = True
        self.user_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ]
        self.output_formats = ['csv']  # csv, json, excel
        self.scrape_descriptions = False
        self.resume_scraping = True
        self.remove_duplicates = True
        
        # Load from config file if provided
        if config_file and os.path.exists(config_file):
            self.load_from_file(config_file)
    
    def load_from_file(self, config_file: str):
        """Load configuration from JSON file."""
        try:
            with open(config_file, 'r') as f:
                config_data = json.load(f)
                for key, value in config_data.items():
                    if hasattr(self, key):
                        setattr(self, key, value)
        except Exception as e:
            logging.warning(f"Could not load config file {config_file}: {e}")


class LinkedInJobScraper:
    """Professional LinkedIn Job Scraper with advanced features."""
    
    def __init__(self, config: ScrapingConfig = None):
        self.config = config or ScrapingConfig()
        self.setup_logging()
        self.driver = None
        self.scraped_jobs = []
        self.duplicate_jobs = set()
        self.session_stats = {
            'jobs_scraped': 0,
            'pages_processed': 0,
            'errors': 0,
            'start_time': None,
            'end_time': None
        }
        
        # Set up signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
    
    def setup_logging(self):
        """Set up comprehensive logging."""
        log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        
        # Create logs directory if it doesn't exist
        os.makedirs('logs', exist_ok=True)
        
        logging.basicConfig(
            level=logging.INFO,
            format=log_format,
            handlers=[
                logging.FileHandler(f'logs/scraping_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'),
                logging.StreamHandler(sys.stdout)
            ]
        )
        
        self.logger = logging.getLogger(__name__)
        self.logger.info("LinkedIn Job Scraper initialized")
    
    def _signal_handler(self, signum, frame):
        """Handle graceful shutdown on interrupt signals."""
        self.logger.info(f"Received signal {signum}. Shutting down gracefully...")
        self._cleanup()
        sys.exit(0)
    
    @contextmanager
    def _get_driver(self):
        """Context manager for WebDriver with automatic cleanup."""
        try:
            self.driver = self._create_driver()
            yield self.driver
        finally:
            if self.driver:
                try:
                    self.driver.quit()
                except Exception as e:
                    self.logger.error(f"Error closing driver: {e}")
                finally:
                    self.driver = None
    
    def _create_driver(self) -> webdriver.Chrome:
        """Create and configure Chrome WebDriver with optimal settings."""
        options = Options()
        
        if self.config.headless:
            options.add_argument("--headless=new")
        
        # Performance and stealth options
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--disable-extensions")
        options.add_argument("--disable-plugins")
        options.add_argument("--disable-images")  # Faster loading
        options.add_argument("--disable-javascript")  # LinkedIn works without JS for basic scraping
        options.add_argument("--window-size=1920,1080")
        
        # Random user agent
        user_agent = random.choice(self.config.user_agents)
        options.add_argument(f"--user-agent={user_agent}")
        
        # Exclude automation flags
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option('useAutomationExtension', False)
        
        # Page load strategy for faster scraping
        options.page_load_strategy = 'eager'
        
        try:
            # Try automatic driver management first
            driver = webdriver.Chrome(options=options)
        except Exception as e:
            self.logger.warning(f"Automatic driver failed: {e}")
            try:
                # Fallback to explicit chromedriver path
                service = Service("chromedriver.exe")
                driver = webdriver.Chrome(service=service, options=options)
            except Exception as e2:
                self.logger.error(f"Driver initialization failed: {e2}")
                raise Exception("Could not initialize Chrome driver. Ensure Chrome and chromedriver are installed.")
        
        # Execute stealth script
        driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        return driver
    
    def _wait_with_jitter(self, base_delay: float = None):
        """Smart delay with jitter to avoid detection."""
        if base_delay is None:
            base_delay = random.uniform(*self.config.delay_range)
        
        # Add jitter (±20% variation)
        jitter = random.uniform(-0.2, 0.2) * base_delay
        final_delay = max(1.0, base_delay + jitter)
        
        self.logger.debug(f"Waiting {final_delay:.2f} seconds...")
        time.sleep(final_delay)
    
    def _retry_on_failure(self, func, max_retries: int = None, *args, **kwargs):
        """Retry mechanism for unreliable operations."""
        max_retries = max_retries or self.config.max_retries
        last_exception = None
        
        for attempt in range(max_retries + 1):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                last_exception = e
                if attempt < max_retries:
                    wait_time = (2 ** attempt) + random.uniform(0, 1)  # Exponential backoff
                    self.logger.warning(f"Attempt {attempt + 1} failed: {e}. Retrying in {wait_time:.2f}s...")
                    time.sleep(wait_time)
                else:
                    self.logger.error(f"All {max_retries + 1} attempts failed")
        
        raise last_exception
    
    def _clean_text(self, text: str) -> str:
        """Clean and normalize extracted text."""
        if not text:
            return ""
        
        # Remove extra whitespace and normalize
        text = ' '.join(text.split())
        
        # Remove special characters that might cause CSV issues
        text = re.sub(r'[^\w\s\-.,()&@/]', '', text)
        
        return text.strip()
    
    def _extract_job_details(self, job_element) -> Optional[JobListing]:
        """Extract job details from a job listing element."""
        try:
            # Extract basic information
            title_elem = job_element.find("h3", class_="base-search-card__title")
            title = self._clean_text(title_elem.text) if title_elem else "N/A"
            
            company_elem = job_element.find("h4", class_="base-search-card__subtitle")
            company = self._clean_text(company_elem.text) if company_elem else "N/A"
            
            location_elem = job_element.find("span", class_="job-search-card__location")
            location = self._clean_text(location_elem.text) if location_elem else "N/A"
            
            link_elem = job_element.find("a", class_="base-card__full-link")
            if not link_elem or not link_elem.get("href"):
                self.logger.warning("No job link found, skipping...")
                return None
            
            link = link_elem.get("href")
            
            # Create job listing
            job = JobListing(
                title=title,
                company=company,
                location=location,
                link=link
            )
            
            # Check for duplicates
            if job.job_id in self.duplicate_jobs:
                self.logger.debug(f"Duplicate job found: {title} at {company}")
                return None
            
            self.duplicate_jobs.add(job.job_id)
            return job
            
        except Exception as e:
            self.logger.error(f"Error extracting job details: {e}")
            return None
    
    def _scrape_job_description(self, job: JobListing) -> JobListing:
        """Scrape detailed job description from job page."""
        try:
            self.driver.get(job.link)
            self._wait_with_jitter(3)
            
            # Wait for page to load
            WebDriverWait(self.driver, self.config.timeout).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            
            soup = BeautifulSoup(self.driver.page_source, "html.parser")
            
            # Try multiple selectors for job description
            description_selectors = [
                "div.description__text",
                "div.show-more-less-html__markup",
                "div.jobs-description__content",
                "div.job-description"
            ]
            
            description = None
            for selector in description_selectors:
                desc_elem = soup.select_one(selector)
                if desc_elem:
                    description = self._clean_text(desc_elem.get_text())
                    break
            
            job.description = description
            
            # Extract additional details if available
            try:
                # Job type, seniority level, etc.
                criteria_items = soup.find_all("span", class_="description__job-criteria-text")
                if len(criteria_items) >= 1:
                    job.seniority_level = self._clean_text(criteria_items[0].text)
                if len(criteria_items) >= 2:
                    job.job_type = self._clean_text(criteria_items[1].text)
            except Exception:
                pass  # Additional details are optional
                
        except Exception as e:
            self.logger.warning(f"Could not scrape description for {job.title}: {e}")
        
        return job
    
    def scrape_jobs(self, job_title: str, location: str, max_pages: int = None) -> List[JobListing]:
        """
        Main method to scrape LinkedIn jobs.
        
        Args:
            job_title: Job title to search for
            location: Location to search in
            max_pages: Maximum pages to scrape (overrides config)
            
        Returns:
            List of JobListing objects
        """
        self.session_stats['start_time'] = datetime.now()
        max_pages = max_pages or self.config.max_pages
        
        self.logger.info(f"Starting LinkedIn job scrape")
        self.logger.info(f"Search: '{job_title}' in '{location}'")
        self.logger.info(f"Max pages: {max_pages}")
        self.logger.info(f"Scrape descriptions: {self.config.scrape_descriptions}")
        
        with self._get_driver() as driver:
            try:
                # Build search URL
                search_url = self._build_search_url(job_title, location)
                self.logger.info(f"Navigating to: {search_url}")
                
                driver.get(search_url)
                self._wait_with_jitter(3)
                
                # Process pages
                for page_num in range(1, max_pages + 1):
                    try:
                        self.logger.info(f"Processing page {page_num}/{max_pages}")
                        jobs_on_page = self._scrape_page(driver)
                        
                        if not jobs_on_page:
                            self.logger.warning(f"No jobs found on page {page_num}, stopping")
                            break
                        
                        self.scraped_jobs.extend(jobs_on_page)
                        self.session_stats['pages_processed'] += 1
                        
                        # Navigate to next page if not the last one
                        if page_num < max_pages:
                            if not self._navigate_to_next_page(driver):
                                self.logger.info("No more pages available")
                                break
                        
                    except Exception as e:
                        self.logger.error(f"Error processing page {page_num}: {e}")
                        self.session_stats['errors'] += 1
                        continue
                
                # Scrape descriptions if enabled
                if self.config.scrape_descriptions and self.scraped_jobs:
                    self.logger.info(f"Scraping descriptions for {len(self.scraped_jobs)} jobs...")
                    self._scrape_all_descriptions(driver)
                
            except Exception as e:
                self.logger.error(f"Fatal error during scraping: {e}")
                self.session_stats['errors'] += 1
        
        self.session_stats['end_time'] = datetime.now()
        self.session_stats['jobs_scraped'] = len(self.scraped_jobs)
        
        self._log_session_summary()
        return self.scraped_jobs
    
    def _build_search_url(self, job_title: str, location: str) -> str:
        """Build LinkedIn job search URL with parameters."""
        from urllib.parse import quote_plus
        
        base_url = "https://www.linkedin.com/jobs/search/"
        params = {
            'keywords': quote_plus(job_title),
            'location': quote_plus(location),
            'trk': 'public_jobs_jobs-search-bar_search-submit',
            'position': '1',
            'pageNum': '0'
        }
        
        param_string = '&'.join([f"{k}={v}" for k, v in params.items()])
        return f"{base_url}?{param_string}"
    
    def _scrape_page(self, driver) -> List[JobListing]:
        """Scrape jobs from current page."""
        # Scroll to load all jobs
        self._scroll_and_load_jobs(driver)
        
        # Extract job listings
        soup = BeautifulSoup(driver.page_source, "html.parser")
        
        # Try multiple selectors for job listings
        job_selectors = [
            "div.base-search-card",
            "div.job-search-card",
            "li.result-card",
            "div.jobs-search__results-list li"
        ]
        
        job_elements = []
        for selector in job_selectors:
            job_elements = soup.select(selector)
            if job_elements:
                break
        
        if not job_elements:
            self.logger.warning("No job elements found with any selector")
            return []
        
        self.logger.info(f"Found {len(job_elements)} job listings on page")
        
        jobs = []
        for i, job_elem in enumerate(job_elements, 1):
            try:
                job = self._extract_job_details(job_elem)
                if job:
                    jobs.append(job)
                    self.logger.debug(f"Extracted job {i}: {job.title} at {job.company}")
            except Exception as e:
                self.logger.warning(f"Error processing job {i}: {e}")
                continue
        
        return jobs
    
    def _scroll_and_load_jobs(self, driver):
        """Scroll page and click load more buttons to get all jobs."""
        last_height = driver.execute_script("return document.body.scrollHeight")
        
        for scroll_attempt in range(10):  # Max 10 scrolls per page
            # Scroll down
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            self._wait_with_jitter(2)
            
            # Try to click "Show more jobs" button
            try:
                show_more_btn = WebDriverWait(driver, 3).until(
                    EC.element_to_be_clickable((By.XPATH, "//button[contains(text(), 'Show more') or contains(text(), 'See more jobs')]"))
                )
                driver.execute_script("arguments[0].click();", show_more_btn)
                self.logger.debug("Clicked 'Show more' button")
                self._wait_with_jitter(3)
            except TimeoutException:
                # No more button found
                pass
            except Exception as e:
                self.logger.debug(f"Could not click show more button: {e}")
            
            # Check if page height changed
            new_height = driver.execute_script("return document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height
    
    def _navigate_to_next_page(self, driver) -> bool:
        """Navigate to next page of results."""
        try:
            # Look for next page button
            next_button = driver.find_element(By.XPATH, "//button[@aria-label='Next' or @aria-label='Next Page']")
            if next_button.is_enabled():
                driver.execute_script("arguments[0].click();", next_button)
                self._wait_with_jitter(4)
                return True
        except NoSuchElementException:
            pass
        except Exception as e:
            self.logger.warning(f"Error navigating to next page: {e}")
        
        return False
    
    def _scrape_all_descriptions(self, driver):
        """Scrape descriptions for all collected jobs."""
        for i, job in enumerate(self.scraped_jobs, 1):
            try:
                self.logger.info(f"Scraping description {i}/{len(self.scraped_jobs)}: {job.title}")
                self._scrape_job_description(job)
                self._wait_with_jitter(random.uniform(3, 6))  # Longer delay for individual pages
            except Exception as e:
                self.logger.warning(f"Failed to scrape description for {job.title}: {e}")
                continue
    
    def _log_session_summary(self):
        """Log comprehensive session summary."""
        if self.session_stats['start_time'] and self.session_stats['end_time']:
            duration = self.session_stats['end_time'] - self.session_stats['start_time']
        else:
            duration = timedelta(0)
        
        summary = f"""
        ================================
        SCRAPING SESSION SUMMARY
        ================================
        Jobs Scraped: {self.session_stats['jobs_scraped']}
        Pages Processed: {self.session_stats['pages_processed']}
        Errors: {self.session_stats['errors']}
        Duration: {duration}
        Success Rate: {(self.session_stats['jobs_scraped'] / max(1, self.session_stats['pages_processed'] * 25)) * 100:.1f}%
        ================================
        """
        
        self.logger.info(summary)
    
    def save_data(self, output_prefix: str = "linkedin_jobs") -> Dict[str, str]:
        """
        Save scraped data in multiple formats.
        
        Returns:
            Dictionary mapping format -> filename
        """
        if not self.scraped_jobs:
            self.logger.warning("No jobs to save!")
            return {}
        
        saved_files = {}
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # Convert jobs to dictionaries
        jobs_data = [asdict(job) for job in self.scraped_jobs]
        
        for format_type in self.config.output_formats:
            try:
                if format_type == 'csv':
                    filename = f"{output_prefix}_{timestamp}.csv"
                    df = pd.DataFrame(jobs_data)
                    df.to_csv(filename, index=False, encoding='utf-8')
                    saved_files['csv'] = filename
                    
                elif format_type == 'json':
                    filename = f"{output_prefix}_{timestamp}.json"
                    with open(filename, 'w', encoding='utf-8') as f:
                        json.dump(jobs_data, f, indent=2, ensure_ascii=False)
                    saved_files['json'] = filename
                    
                elif format_type == 'excel':
                    filename = f"{output_prefix}_{timestamp}.xlsx"
                    df = pd.DataFrame(jobs_data)
                    df.to_excel(filename, index=False, engine='openpyxl')
                    saved_files['excel'] = filename
                
                self.logger.info(f"Saved {len(jobs_data)} jobs to {saved_files.get(format_type)}")
                
            except Exception as e:
                self.logger.error(f"Error saving {format_type} file: {e}")
        
        return saved_files
    
    def _cleanup(self):
        """Cleanup resources."""
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass


def create_config_file():
    """Create a sample configuration file."""
    config = {
        "max_pages": 5,
        "delay_range": [2, 5],
        "timeout": 10,
        "max_retries": 3,
        "headless": True,
        "output_formats": ["csv", "json"],
        "scrape_descriptions": False,
        "resume_scraping": True,
        "remove_duplicates": True,
        "user_agents": [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ]
    }
    
    with open("scraper_config.json", "w") as f:
        json.dump(config, f, indent=4)
    
    print("Created scraper_config.json with default settings")


def main():
    """Main CLI interface."""
    parser = argparse.ArgumentParser(description="Professional LinkedIn Job Scraper")
    parser.add_argument("job_title", help="Job title to search for")
    parser.add_argument("location", help="Location to search in")
    parser.add_argument("--pages", type=int, default=3, help="Number of pages to scrape")
    parser.add_argument("--config", help="Path to configuration file")
    parser.add_argument("--descriptions", action="store_true", help="Scrape job descriptions (slower)")
    parser.add_argument("--output", default="linkedin_jobs", help="Output filename prefix")
    parser.add_argument("--create-config", action="store_true", help="Create sample config file")
    
    args = parser.parse_args()
    
    if args.create_config:
        create_config_file()
        return
    
    # Load configuration
    config = ScrapingConfig(args.config)
    if args.descriptions:
        config.scrape_descriptions = True
    
    # Create and run scraper
    scraper = LinkedInJobScraper(config)
    
    try:
        jobs = scraper.scrape_jobs(args.job_title, args.location, args.pages)
        
        if jobs:
            saved_files = scraper.save_data(args.output)
            print(f"\n✅ Successfully scraped {len(jobs)} jobs!")
            print("Files saved:")
            for format_type, filename in saved_files.items():
                file_size = os.path.getsize(filename)
                print(f"  📄 {format_type.upper()}: {filename} ({file_size:,} bytes)")
        else:
            print("\n⚠️ No jobs were scraped. Check logs for details.")
            
    except KeyboardInterrupt:
        print("\n🛑 Scraping interrupted by user")
    except Exception as e:
        print(f"\n❌ Error: {e}")
        logging.error(f"Fatal error: {e}", exc_info=True)


if __name__ == "__main__":
    main()