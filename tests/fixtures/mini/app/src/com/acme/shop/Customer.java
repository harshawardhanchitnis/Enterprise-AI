package com.acme.shop;

import java.util.ArrayList;
import java.util.List;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.OneToMany;
import jakarta.persistence.Table;

@Entity
@Table(name = "customers")
public class Customer extends Party {

	@Column
	private String phone;

	@OneToMany
	@JoinColumn(name = "customer_id")
	private final List<Order> orders = new ArrayList<>();

	public String getPhone() {
		return this.phone;
	}

	public void setPhone(String phone) {
		this.phone = phone;
	}

	public void addOrder(Order order) {
		orders.add(order);
	}

}
